//! One file: reading, writing, deleting, moving and copying it.

use std::{collections::HashMap, sync::Arc};
use axum::{Json, body::Body, extract::{FromRequest, Multipart, Path, Query, Request, State}, http::{HeaderMap, Method, StatusCode, header}, response::Response};
use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use kernel::{Ctx, Error, Open, Result, events::Events};
use serde::Deserialize;
use serde_json::{Value, json};
use tokio_postgres::Row;
use crate::{Files, bucket::{Action, Bucket, Judge}, names, picture::Wish, serve::{Cache, How}, upload::Upload};

type S = State<Arc<Files>>;
pub type At = Path<(String, String)>;

#[derive(Clone, Debug)]
pub struct Object { pub bucket: String, pub name: String, pub blob: String, pub owner_id: Option<String>, pub size: i64, pub content_type: String, pub etag: String, pub metadata: Value, pub created_at: DateTime<Utc>, pub updated_at: DateTime<Utc> }
pub const COLUMNS: &str = "o.bucket, o.name, o.blob, o.owner_id, o.size, o.content_type, o.etag, o.metadata, o.created_at, o.updated_at";
impl Object {
    pub fn from(r: &Row) -> Self { Self { bucket: r.get(0), name: r.get(1), blob: r.get(2), owner_id: r.get(3), size: r.get(4), content_type: r.get(5), etag: r.get(6), metadata: r.get(7), created_at: r.get(8), updated_at: r.get(9) } }
    /// What policies see.
    pub fn record(&self) -> Value {
        let folder = self.name.split_once('/').map_or("", |(first, _)| first);
        json!({"name": self.name, "bucket": self.bucket, "folder": folder, "owner_id": self.owner_id, "size": self.size, "content_type": self.content_type, "metadata": self.metadata, "created_at": self.created_at})
    }
    fn event(&self) -> Value { json!({"bucket": self.bucket, "key": self.name, "size": self.size, "content_type": self.content_type, "etag": self.etag, "owner_id": self.owner_id}) }
    pub fn stored(&self, files: &Files) -> Value { json!({"bucket": self.bucket, "key": self.name, "size": self.size, "content_type": self.content_type, "etag": self.etag, "url": files.url(&self.bucket, &self.name)}) }
}
/// On whose behalf a file changes, once that was allowed.
pub struct By { pub actor: Option<String>, pub depth: i32 }
impl By { pub fn of(ctx: &Ctx) -> Self { Self { actor: ctx.actor().map(Into::into), depth: ctx.depth } } }

pub fn hidden() -> Error { Error::not_found("There is no such file.") }

impl Files {
    pub fn url(&self, bucket: &str, name: &str) -> String { format!("{}/storage/v1/files/{bucket}/{}", self.app.settings.public_url, names::encode(name)) }
    pub async fn find(&self, client: &impl GenericClient, bucket: &str, name: &str, lock: &str) -> Result<Option<Object>> {
        Ok(client.query_opt(&client.prepare_cached(&format!("SELECT {COLUMNS} FROM files.objects o WHERE o.bucket = $1 AND o.name = $2 {lock}")).await?, &[&bucket, &name]).await?.as_ref().map(Object::from))
    }
    /// A file this caller may do something with. One they may not is as good as missing: its name is not given away.
    pub async fn seen(&self, judge: &Judge, bucket: &Bucket, name: &str, action: Action) -> Result<Object> {
        names::file(name)?;
        judge.ever(bucket, action)?;
        self.find(&self.app.db().await?, &bucket.name, name, "").await?.filter(|o| judge.may(bucket, action, &o.record())).ok_or_else(hidden)
    }
    /// One change at a time to each of these names, also while there is no file yet.
    pub async fn lock(&self, client: &impl GenericClient, places: &mut [(&str, &str)]) -> Result<()> {
        places.sort_unstable();
        for (bucket, name) in places { client.execute("SELECT pg_advisory_xact_lock(hashtextextended($1, 7))", &[&format!("{bucket}/{name}")]).await?; }
        Ok(())
    }
    /// Puts a file in its place, over the one that was there. The name is locked, and both were allowed.
    pub async fn place(&self, client: &impl GenericClient, new: &Object, old: Option<&Object>, by: &By) -> Result<Object> {
        let sql = "INSERT INTO files.objects AS o (bucket, name, blob, owner_id, size, content_type, etag, metadata) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            ON CONFLICT (bucket, name) DO UPDATE SET blob = excluded.blob, owner_id = excluded.owner_id, size = excluded.size, content_type = excluded.content_type, etag = excluded.etag, metadata = excluded.metadata, updated_at = now()";
        let row = client.query_one(&format!("{sql} RETURNING {COLUMNS}"), &[&new.bucket, &new.name, &new.blob, &new.owner_id, &new.size, &new.content_type, &new.etag, &new.metadata]).await?;
        if let Some(old) = old { self.let_go(client, &old.blob).await?; }
        let placed = Object::from(&row);
        let mut event = placed.event();
        event["replaced"] = json!(old.is_some());
        Events::emit(client, "file.created", &event, by.actor.as_deref(), by.depth).await?;
        Ok(placed)
    }
    /// Its bytes go once nobody can still be reading them, unless another file has them too.
    pub async fn let_go(&self, client: &impl GenericClient, blob: &str) -> Result<()> {
        client.execute("INSERT INTO files.loose (blob, arriving, due) VALUES ($1, false, now() + make_interval(secs => $2)) ON CONFLICT (blob) DO UPDATE SET arriving = false, due = excluded.due", &[&blob, &self.limits.linger.as_secs_f64()]).await?;
        Ok(())
    }
    async fn remove(&self, client: &impl GenericClient, object: &Object, by: &By) -> Result<()> {
        client.execute("DELETE FROM files.objects WHERE bucket = $1 AND name = $2", &[&object.bucket, &object.name]).await?;
        Events::emit(client, "file.deleted", &object.event(), by.actor.as_deref(), by.depth).await?;
        Ok(())
    }
}

/// `?download` saves the file under its own name, `?download=name` under another.
pub fn save(asked: Option<String>) -> Option<String> { asked.filter(|d| !matches!(d.as_str(), "0" | "false")).map(|d| if matches!(d.as_str(), "1" | "true") { String::new() } else { d }) }
#[derive(Deserialize)] pub struct Asked { pub download: Option<String> }
pub async fn get(State(files): S, ctx: Open, Path((bucket, key)): At, Query(asked): Query<Asked>, method: Method, headers: HeaderMap) -> Result<Response> { files.send(&ctx, &bucket, &key, asked, None, method, &headers).await }
/// The same, and pictures in another size: `?width=200&format=auto`.
pub async fn show(State(files): S, ctx: Open, Path((bucket, key)): At, Query(mut query): Query<HashMap<String, String>>, method: Method, headers: HeaderMap) -> Result<Response> {
    let wish = Wish::read(&query)?;
    files.send(&ctx, &bucket, &key, Asked { download: query.remove("download") }, wish, method, &headers).await
}
impl Files {
    #[allow(clippy::too_many_arguments)]
    async fn send(&self, ctx: &Ctx, bucket: &str, key: &str, asked: Asked, wish: Option<Wish>, method: Method, headers: &HeaderMap) -> Result<Response> {
        let bucket = self.bucket(bucket).await?;
        let object = self.seen(&Judge::new(&self.app, ctx), &bucket, key, Action::Read).await?;
        let cache = if bucket.public { Cache::Public(bucket.cache_seconds) } else { Cache::Private(bucket.cache_seconds) };
        let how = How { head: method == Method::HEAD, save: save(asked.download), cache };
        match wish { Some(wish) => self.picture(&object, wish, how, headers).await, None => self.serve(&object, how, headers).await }
    }
}

fn text(headers: &HeaderMap, name: impl header::AsHeaderName) -> Option<String> { headers.get(name)?.to_str().ok().map(str::to_owned) }
const MOST_METADATA: usize = 2048;
fn metadata(headers: &HeaderMap) -> Result<Option<Value>> {
    let Some(raw) = headers.get("x-pawabase-metadata") else { return Ok(None) };
    if raw.len() > MOST_METADATA { return Err(Error::invalid("A file's metadata can have 2048 bytes at most.")); }
    serde_json::from_slice::<Value>(raw.as_bytes()).ok().filter(Value::is_object).map(Some).ok_or_else(|| Error::invalid("The header x-pawabase-metadata takes a JSON object."))
}
impl Files {
    /// Takes the file out of a request: its body, or the one file of a form.
    pub async fn take(self: &Arc<Self>, upload: Upload<'_>, request: Request) -> Result<Object> {
        let kind = text(request.headers(), header::CONTENT_TYPE).unwrap_or_default();
        if !kind.to_ascii_lowercase().starts_with("multipart/form-data") {
            if let Some(length) = text(request.headers(), header::CONTENT_LENGTH).and_then(|l| l.parse::<u64>().ok()) { upload.fits(length)?; }
            return self.upload(upload, &kind, request.into_body().into_data_stream()).await;
        }
        let bad = |_| Error::invalid("The form could not be read.");
        let mut form = Multipart::from_request(request, &()).await.map_err(|_| Error::invalid("The form could not be read."))?;
        while let Some(field) = form.next_field().await.map_err(bad)? {
            if field.name() == Some("file") || field.file_name().is_some() { let kind = field.content_type().unwrap_or_default().to_owned(); return self.upload(upload, &kind, field).await; }
        }
        Err(Error::invalid("The form has no file in it. Send it as the field \"file\"."))
    }
}
pub async fn put(State(files): S, ctx: Ctx, Path((bucket, key)): At, request: Request<Body>) -> Result<(StatusCode, Json<Value>)> {
    names::file(&key)?;
    let bucket = files.bucket(&bucket).await?;
    let judge = Judge::new(&files.app, &ctx);
    judge.ever(&bucket, Action::Write)?;
    let upload = Upload { most: bucket.most(), only: None, metadata: metadata(request.headers())?, only_new: text(request.headers(), header::IF_NONE_MATCH).as_deref() == Some("*"), owner: ctx.caller.as_ref().map(|c| c.id.clone()),
        by: By::of(&ctx), allowed: Box::new(|new, old| judge.may(&bucket, Action::Write, &new.record()) && old.is_none_or(|old| judge.may(&bucket, Action::Write, &old.record()))), bucket: &bucket, key: &key };
    // what cannot depend on the bytes is refused before they are sent
    if !judge.looks_at(&bucket, Action::Write, &["size", "content_type"]) { upload.check(&files, None).await?; }
    let object = files.take(upload, request).await?;
    Ok((StatusCode::CREATED, Json(object.stored(&files))))
}
pub async fn delete(State(files): S, ctx: Ctx, Path((bucket, key)): At) -> Result<StatusCode> {
    names::file(&key)?;
    let bucket = files.bucket(&bucket).await?;
    let judge = Judge::new(&files.app, &ctx);
    judge.ever(&bucket, Action::Delete)?;
    let mut client = files.app.db().await?;
    let tx = client.transaction().await?;
    let object = files.find(&tx, &bucket.name, &key, "FOR UPDATE").await?.filter(|o| judge.may(&bucket, Action::Delete, &o.record())).ok_or_else(hidden)?;
    files.remove(&tx, &object, &By::of(&ctx)).await?;
    files.let_go(&tx, &object.blob).await?;
    tx.commit().await?;
    files.app.events.wake();
    Ok(StatusCode::NO_CONTENT)
}

#[derive(Deserialize)] #[serde(deny_unknown_fields)]
pub struct Target { to: String, bucket: Option<String>, #[serde(default)] overwrite: bool }
/// Links people were given to the file end with its old name.
pub async fn rename(State(files): S, ctx: Ctx, Path((bucket, key)): At, Json(target): Json<Target>) -> Result<Json<Value>> { files.transfer(&ctx, &bucket, &key, target, true).await }
pub async fn copy(State(files): S, ctx: Ctx, Path((bucket, key)): At, Json(target): Json<Target>) -> Result<Json<Value>> { files.transfer(&ctx, &bucket, &key, target, false).await }
impl Files {
    async fn transfer(&self, ctx: &Ctx, from: &str, key: &str, target: Target, away: bool) -> Result<Json<Value>> {
        names::file(key)?;
        names::file(&target.to)?;
        let (from, to) = (self.bucket(from).await?, self.bucket(target.bucket.as_deref().unwrap_or(from)).await?);
        if from.name == to.name && key == target.to { return Err(Error::invalid("The file is there already.")); }
        let judge = Judge::new(&self.app, ctx);
        judge.ever(&from, Action::Read)?;
        if away { judge.ever(&from, Action::Delete)?; }
        judge.ever(&to, Action::Write)?;
        let refused = || Error::forbidden("The bucket's policy does not allow this.");
        let mut client = self.app.db().await?;
        let tx = client.transaction().await?;
        self.lock(&tx, &mut [(&from.name, key), (&to.name, &target.to)]).await?;
        let source = self.find(&tx, &from.name, key, "FOR UPDATE").await?.filter(|o| judge.may(&from, Action::Read, &o.record())).ok_or_else(hidden)?;
        if away && !judge.may(&from, Action::Delete, &source.record()) { return Err(refused()); }
        let owner_id = if away { source.owner_id.clone() } else { ctx.caller.as_ref().map(|c| c.id.clone()) };
        let old = self.find(&tx, &to.name, &target.to, "FOR UPDATE").await?;
        let new = Object { bucket: to.name.clone(), name: target.to, owner_id, created_at: chrono::Utc::now(), ..source.clone() };
        if !judge.may(&to, Action::Write, &new.record()) || old.as_ref().is_some_and(|o| !judge.may(&to, Action::Write, &o.record())) { return Err(refused()); }
        if old.is_some() && !target.overwrite { return Err(Error::conflict("There is a file with that name already.").code("already_exists")); }
        to.accepts(&new.content_type, new.size)?;
        if away { self.remove(&tx, &source, &By::of(ctx)).await?; }
        let placed = self.place(&tx, &new, old.as_ref(), &By::of(ctx)).await?;
        tx.commit().await?;
        self.app.events.wake();
        Ok(Json(placed.stored(self)))
    }
}
