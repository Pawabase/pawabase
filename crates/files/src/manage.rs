//! What Studio and secret keys manage: buckets, and what is in them.

use std::sync::{Arc, atomic::Ordering};
use axum::{Json, extract::{Path, Query, State}, http::StatusCode};
use kernel::{Admin, Error, Result, app::audit, policy::Params};
use serde::Deserialize;
use serde_json::{Map, Value, json};
use crate::{Files, bucket::{Bucket, Pictures, COLUMNS, MOST_SIZE, check, write_uses}, list::{folders, under}, names, object::{self, Object}};

type S = State<Arc<Files>>;
#[derive(Deserialize)] pub struct Page { #[serde(default)] q: String, page: Option<i64>, per_page: Option<i64> }
fn at(page: Option<i64>, per_page: Option<i64>) -> (i64, i64) { (page.unwrap_or(1).clamp(1, 1_000_000), per_page.unwrap_or(50).clamp(1, 200)) }

pub async fn buckets(State(files): S, _: Admin, Query(query): Query<Page>) -> Result<Json<Value>> {
    let (page, per_page) = at(query.page, query.per_page);
    let sql = format!("SELECT {COLUMNS}, count(*) OVER (), (SELECT count(*) FROM files.objects o WHERE o.bucket = b.name), (SELECT coalesce(sum(o.size), 0)::bigint FROM files.objects o WHERE o.bucket = b.name)
        FROM files.buckets b WHERE strpos(name, $1) > 0 ORDER BY name LIMIT $2 OFFSET $3");
    let rows = files.app.db().await?.query(&sql, &[&query.q, &per_page, &((page - 1) * per_page)]).await?;
    let data: Vec<Value> = rows.iter().map(|r| { let mut b = Bucket::from(r).manage(); b["files"] = json!(r.get::<_, i64>(15)); b["bytes"] = json!(r.get::<_, i64>(16)); b }).collect();
    Ok(Json(json!({"data": data, "page": page, "per_page": per_page, "total": rows.first().map_or(0, |r| r.get::<_, i64>(14))})))
}
pub async fn bucket(State(files): S, _: Admin, Path(name): Path<String>) -> Result<Json<Value>> { files.read_buckets().await?; Ok(Json(files.bucket(&name).await?.manage())) }

/// What a bucket says about itself. A change names only what changes; `null` goes back to the usual.
#[derive(Default)] struct Draft { public: bool, policies: [Option<Value>; 5], pictures: Pictures, max_size: Option<i64>, types: Vec<String>, cache_seconds: i32, description: String }
impl Draft {
    fn of(b: &Bucket) -> Self { Self { public: b.public, policies: b.policies.clone(), pictures: b.pictures.clone(), max_size: b.max_size, types: b.types.clone(), cache_seconds: b.cache_seconds, description: b.description.clone() } }
    fn apply(&mut self, given: Map<String, Value>) -> Result<()> {
        let wrong = |what: &str| Error::invalid(what.to_owned());
        for (name, value) in given {
            match name.as_str() {
                "name" => {}
                "public" => self.public = value.as_bool().ok_or_else(|| wrong("\"public\" is true or false."))?,
                "max_size" if value.is_null() => self.max_size = None,
                "max_size" => self.max_size = Some(value.as_i64().filter(|n| (1..=MOST_SIZE).contains(n)).ok_or_else(|| wrong("\"max_size\" is a number of bytes, up to 5 GB."))?),
                "cache_seconds" => self.cache_seconds = value.as_i64().filter(|n| (0..=31_536_000).contains(n)).ok_or_else(|| wrong("\"cache_seconds\" goes from 0 to a year."))? as i32,
                "pictures" => { self.pictures = serde_json::from_value(value).map_err(|e| wrong(&format!("\"pictures\" cannot be read: {e}.")))?; self.pictures.check()?; }
                "description" => self.description = value.as_str().filter(|d| d.len() <= 500).ok_or_else(|| wrong("\"description\" is a text of 500 letters at most."))?.into(),
                "types" => {
                    let types: Vec<String> = serde_json::from_value(value).map_err(|_| wrong("\"types\" is a list like [\"image/*\", \"application/pdf\"]."))?;
                    if types.len() > 100 { return Err(wrong("A bucket names 100 types at most.")); }
                    self.types = types.iter().map(|t| t.trim().to_ascii_lowercase()).collect();
                    let fits = |t: &String| t.len() <= 127 && t.split_once('/').is_some_and(|(a, b)| !a.is_empty() && (b == "*" || !b.is_empty() && !b.contains(['/', '*', ';', ' '])) && (!a.contains('*') || t == "*/*"));
                    if let Some(bad) = self.types.iter().find(|t| !fits(t)) { return Err(wrong(&format!("\"{bad}\" is not a type like image/png or image/*."))); }
                }
                "policies" => {
                    let Value::Object(policies) = value else { return Err(wrong("\"policies\" has read, write, delete and list.")) };
                    for (part, policy) in policies {
                        let i = ["read", "write", "delete", "list", "update"].iter().position(|p| *p == part).ok_or_else(|| wrong(&format!("There is no policy for \"{part}\": there is read, write, update, delete and list.")))?;
                        self.policies[i] = Some(policy).filter(|p| !p.is_null());
                    }
                }
                other => return Err(wrong(&format!("A bucket has no \"{other}\"."))),
            }
        }
        Ok(())
    }
}
impl Files {
    async fn save(&self, admin: &Admin, name: &str, draft: Draft, new: bool) -> Result<Json<Value>> {
        check(&draft.policies, &self.app.catalog().policies)?;
        let mut client = self.app.db().await?;
        let tx = client.transaction().await?;
        let [read, write, delete, list, update] = &draft.policies;
        let sql = if new { "INSERT INTO files.buckets (name, public, \"read\", \"write\", \"delete\", list, max_size, types, cache_seconds, description, \"update\", pictures) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12) ON CONFLICT DO NOTHING" }
            else { "UPDATE files.buckets SET public = $2, \"read\" = $3, \"write\" = $4, \"delete\" = $5, list = $6, max_size = $7, types = $8, cache_seconds = $9, description = $10, \"update\" = $11, pictures = $12, updated_at = now() WHERE name = $1" };
        let row = tx.query_opt(&format!("{sql} RETURNING {COLUMNS}"), &[&name, &draft.public, read, write, delete, list, &draft.max_size, &draft.types, &draft.cache_seconds, &draft.description, update, &json!(draft.pictures)]).await?;
        let Some(row) = row else { return Err(if new { Error::conflict(format!("There is a bucket called \"{name}\" already.")).code("already_exists") } else { Error::not_found("There is no such bucket.") }) };
        write_uses(&tx, name, &draft.policies).await?;
        let bucket = Bucket::from(&row).manage();
        audit(&tx, admin, if new { "files.bucket.created" } else { "files.bucket.changed" }, name, json!({"public": draft.public, "policies": bucket["policies"]})).await?;
        tx.commit().await?;
        drop(client);
        self.read_buckets().await?;
        Ok(Json(bucket))
    }
}
pub async fn create(State(files): S, admin: Admin, Json(given): Json<Map<String, Value>>) -> Result<(StatusCode, Json<Value>)> {
    let name = given.get("name").and_then(Value::as_str).unwrap_or_default().to_owned();
    names::bucket(&name)?;
    let mut draft = Draft::default();
    draft.apply(given)?;
    Ok((StatusCode::CREATED, files.save(&admin, &name, draft, true).await?))
}
pub async fn change(State(files): S, admin: Admin, Path(name): Path<String>, Json(given): Json<Map<String, Value>>) -> Result<Json<Value>> {
    if given.get("name").is_some_and(|n| *n != json!(name)) { return Err(Error::invalid("A bucket keeps its name: addresses of its files have it in them.")); }
    files.read_buckets().await?;
    let mut draft = Draft::of(&*files.bucket(&name).await?);
    draft.apply(given)?;
    files.save(&admin, &name, draft, false).await
}

#[derive(Deserialize)] pub struct Delete { files: Option<String> }
/// How many files go in one step, so that no table is held for long.
const STEP: i64 = 1000;
/// A bucket with files in it stays, unless `?files=delete` says they go too. That sends no event for each of them.
pub async fn delete(State(files): S, admin: Admin, Path(name): Path<String>, Query(asked): Query<Delete>) -> Result<StatusCode> {
    files.read_buckets().await?;
    files.bucket(&name).await?;
    let mut client = files.app.db().await?;
    let mut gone = 0;
    if asked.files.as_deref() == Some("delete") {
        loop {
            let sql = "WITH gone AS (DELETE FROM files.objects WHERE bucket = $1 AND name IN (SELECT name FROM files.objects WHERE bucket = $1 LIMIT $2 FOR UPDATE) RETURNING blob),
                loose AS (INSERT INTO files.loose (blob, arriving, due) SELECT DISTINCT blob, false, now() + make_interval(secs => $3) FROM gone ON CONFLICT (blob) DO UPDATE SET arriving = false, due = excluded.due) SELECT count(*) FROM gone";
            let n: i64 = client.query_one(sql, &[&name, &STEP, &files.limits.linger.as_secs_f64()]).await?.get(0);
            gone += n;
            if n == 0 { break; }
        }
    }
    let tx = client.transaction().await?;
    tx.query_opt("SELECT FROM files.buckets WHERE name = $1 FOR UPDATE", &[&name]).await?;
    if tx.query_opt("SELECT FROM files.objects WHERE bucket = $1 LIMIT 1", &[&name]).await?.is_some() { return Err(Error::conflict("The bucket has files in it. Delete them first, or add ?files=delete.").code("bucket_not_empty")); }
    tx.execute("DELETE FROM files.buckets WHERE name = $1", &[&name]).await?;
    write_uses(&tx, &name, &Default::default()).await?;
    audit(&tx, &admin, "files.bucket.deleted", &name, json!({"files": gone})).await?;
    tx.commit().await?;
    drop(client);
    files.read_buckets().await?;
    Ok(StatusCode::NO_CONTENT)
}

/// `deep` lists what is in folders too, as does looking for something with `q`.
#[derive(Deserialize)] pub struct Look { #[serde(default)] prefix: String, #[serde(default)] q: String, #[serde(default)] deep: bool, page: Option<i64>, per_page: Option<i64> }
pub async fn objects(State(files): S, _: Admin, Path(name): Path<String>, Query(look): Query<Look>) -> Result<Json<Value>> {
    let bucket = files.bucket(&name).await?;
    let (page, per_page) = at(look.page, look.per_page);
    let prefix = look.prefix.trim_start_matches('/');
    let mut params = Params::default();
    let mut wanted = under(&bucket.name, prefix, &mut params);
    let client = files.app.db().await?;
    let mut within = vec![];
    if !look.q.is_empty() { wanted = format!("{wanted} AND strpos(lower(o.name), lower({})) > 0", params.text(look.q)); }
    else if !look.deep {
        if page == 1 { within = folders(&client, &wanted, prefix, &params).await?; }
        wanted = format!("{wanted} AND strpos(substr(o.name, {}), '/') = 0", prefix.chars().count() + 1);
    }
    let rows = client.query(&format!("SELECT {}, count(*) OVER () FROM files.objects o WHERE {wanted} ORDER BY o.name LIMIT {per_page} OFFSET {}", object::COLUMNS, (page - 1) * per_page), &params.refs()).await?;
    let data: Vec<Value> = rows.iter().map(|r| {
        let o = Object::from(r);
        json!({"name": o.name, "size": o.size, "content_type": o.content_type, "etag": o.etag, "owner_id": o.owner_id, "metadata": o.metadata, "created_at": o.created_at, "updated_at": o.updated_at, "url": files.url(&o.bucket, &o.name)})
    }).collect();
    Ok(Json(json!({"data": data, "folders": within, "page": page, "per_page": per_page, "total": rows.first().map_or(0, |r| r.get::<_, i64>(10))})))
}
pub async fn stats(State(files): S, _: Admin) -> Result<Json<Value>> {
    let rows = files.app.db().await?.query("SELECT b.name, count(o.name), coalesce(sum(o.size), 0)::bigint FROM files.buckets b LEFT JOIN files.objects o ON o.bucket = b.name GROUP BY b.name ORDER BY 3 DESC, 1", &[]).await?;
    let (count, bytes) = rows.iter().fold((0, 0), |(c, b), r| (c + r.get::<_, i64>(1), b + r.get::<_, i64>(2)));
    let buckets: Vec<Value> = rows.iter().take(200).map(|r| json!({"name": r.get::<_, String>(0), "count": r.get::<_, i64>(1), "bytes": r.get::<_, i64>(2)})).collect();
    Ok(Json(json!({"count": count, "bytes": bytes, "buckets": buckets, "uploads_refused": files.refused.load(Ordering::Relaxed)})))
}
