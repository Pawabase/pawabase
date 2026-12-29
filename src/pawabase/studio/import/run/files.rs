//! Copying files: each goes from their storage into ours as it arrives.

use std::time::Instant;

use ax1s_db::{Record, sql};
use ax1s_http::{Body, HeaderMap, Method, header};
use futures::future::join_all;
use serde_json::{Value, json};

use super::{Move, Went};
use crate::engine::{Error, Result, net};
use crate::studio::{import::source::client, request::encode};

/// How many names are looked at in one go, and how many files travel at the same time.
const NAMES: i64 = 40;
const TOGETHER: usize = 4;

struct File {
    name: String,
    size: i64,
    kind: String,
    owner: Option<String>,
}

fn path(name: &str) -> String {
    name.split('/').map(encode).collect::<Vec<_>>().join("/")
}

impl Move {
    pub(super) async fn files(&mut self, at: usize) -> Result<Went> {
        let bucket = self.plan.buckets[at].clone();
        if self.place.is_null() {
            if !self.results["files"].is_array() {
                self.results["files"] = json!([]);
            }
            let result = json!({"bucket": bucket.name, "copied": 0, "skipped": 0, "failed": 0});
            self.results["files"].as_array_mut().expect("a list").push(result);
            self.place = json!("");
        }
        let last = self.place.as_str().unwrap_or_default().to_owned();
        let found: Vec<File> = self
            .source
            .all::<Record>(sql!(
                "SELECT o.name, coalesce((o.metadata ->> 'size')::bigint, 0),
                    coalesce(o.metadata ->> 'mimetype', 'application/octet-stream'),
                    coalesce(to_jsonb(o) ->> 'owner_id', to_jsonb(o) ->> 'owner')
                FROM storage.objects o WHERE o.bucket_id = {bucket.source}
                    AND o.name COLLATE \"C\" > {last} ORDER BY o.name COLLATE \"C\" LIMIT {NAMES}"
            ))
            .await?
            .iter()
            .map(|row| File {
                name: row.get(0),
                size: row.get(1),
                kind: row.get(2),
                owner: row.get(3),
            })
            .collect();
        let Some(next) = found.last().map(|file| file.name.clone()) else {
            return Ok(Went::Done);
        };
        let names: Vec<String> = found.iter().map(|file| file.name.clone()).collect();
        let here: Vec<String> = self
            .studio
            .db()
            .values(sql!(
                "SELECT name FROM files.objects WHERE bucket = {bucket.name} AND name = ANY({names})"
            ))
            .await?;
        let (mut copied, mut skipped, mut problems) = (0, 0, Vec::new());
        let web = client(self.studio.app.settings.functions.private_network);
        let mut left = Vec::new();
        for file in &found {
            if here.contains(&file.name) {
                skipped += 1;
            // what the dashboard there keeps an empty folder with
            } else if !file.name.ends_with(".emptyFolderPlaceholder") {
                left.push(file);
            }
        }
        let mut left = left.into_iter();
        let mut stopped = None;
        loop {
            let some: Vec<&File> = left.by_ref().take(TOGETHER).collect();
            let Some(last) = some.last().map(|file| file.name.clone()) else { break };
            let mut going = Vec::new();
            for file in &some {
                going.push(self.file(&web, &bucket.source, &bucket.name, file));
            }
            for (file, went) in some.iter().zip(join_all(going).await) {
                match went {
                    Ok(()) => copied += 1,
                    Err(error) => problems.push(format!("{}: {}", file.name, error.message)),
                }
            }
            if Instant::now() > self.until {
                stopped = Some(last);
                break;
            }
        }
        self.place = json!(stopped.unwrap_or(next));
        let failed = problems.len() as i64;
        if let Some(result) = self.results["files"].as_array_mut().and_then(|all| all.last_mut()) {
            for (name, more) in [("copied", copied), ("skipped", skipped), ("failed", failed)] {
                result[name] = json!(result[name].as_i64().unwrap_or(0) + more);
            }
            let mut errors: Vec<Value> = result["errors"].as_array().cloned().unwrap_or_default();
            errors.extend(problems.into_iter().map(Value::from));
            errors.truncate(5);
            result["errors"] = json!(errors);
        }
        self.progress(&format!("files:{}", bucket.name), copied + skipped + failed, bucket.files);
        Ok(Went::On)
    }

    async fn file(&self, web: &reqwest::Client, from: &str, to: &str, file: &File) -> Result<()> {
        let private = self.studio.app.settings.functions.private_network;
        let url = net::check(
            &format!(
                "{}/storage/v1/object/authenticated/{}/{}",
                self.keys.project_url,
                encode(from),
                path(&file.name)
            ),
            private,
        )?;
        let key = &self.keys.service_role_key;
        let answer = web
            .get(url)
            .bearer_auth(key)
            .header("apikey", key)
            .send()
            .await
            .map_err(|_| Error::unavailable("Supabase's storage did not answer."))?;
        if !answer.status().is_success() {
            let text = format!("Supabase's storage answered {}.", answer.status().as_u16());
            return Err(Error::invalid(text));
        }
        let mut headers = HeaderMap::new();
        if let Ok(kind) = file.kind.parse() {
            headers.insert(header::CONTENT_TYPE, kind);
        }
        if file.size > 0 {
            headers.insert(header::CONTENT_LENGTH, file.size.into());
        }
        let address = format!("/storage/v1/object/{}/{}", encode(to), path(&file.name));
        let body = Body::stream(answer.bytes_stream());
        let saved = self.studio.send(Method::PUT, &address, headers, body).await?;
        let status = saved.status();
        let bytes = saved.into_body().bytes(1 << 20).await?;
        if !status.is_success() {
            let said: Value = serde_json::from_slice(&bytes).unwrap_or_default();
            return Err(Error::invalid(said["message"].as_str().unwrap_or("It was not taken.")));
        }
        if let Some(owner) = &file.owner {
            self.studio
                .db()
                .run(sql!(
                    "UPDATE files.objects SET owner_id = {owner} \
                        WHERE bucket = {to} AND name = {file.name}"
                ))
                .await?;
        }
        Ok(())
    }
}
