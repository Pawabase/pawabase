//! What is in a bucket, as far as the caller may see.

use std::sync::Arc;
use axum::{Json, extract::{Path, Query, State}};
use deadpool_postgres::GenericClient;
use kernel::{Ctx, Error, Result, policy::{Params, Where}};
use serde::Deserialize;
use serde_json::{Value, json};
use crate::{Files, bucket::{Action, Judge}, object::{COLUMNS, Object}};

const FOLDERS: usize = 1000;

pub async fn buckets(State(files): State<Arc<Files>>, _: Ctx) -> Result<Json<Value>> { Ok(Json(json!({"data": files.buckets().await?.list().iter().map(|b| b.shown()).collect::<Vec<_>>()}))) }

/// The files of a bucket under a prefix, as SQL. Its names sort by their bytes, so the index finds them.
pub fn under(bucket: &str, prefix: &str, params: &mut Params) -> String {
    let bucket = params.text(bucket);
    if prefix.is_empty() { return format!("o.bucket = {bucket}"); }
    let (from, to) = (params.text(prefix), params.text(format!("{prefix}\u{10FFFF}")));
    format!("o.bucket = {bucket} AND o.name >= {from} AND o.name < {to} AND starts_with(o.name, {from})")
}
/// The folders right below a prefix. Each is found by skipping the one before, not by reading what is in it.
pub async fn folders(client: &impl GenericClient, wanted: &str, prefix: &str, params: &Params) -> Result<Vec<String>> {
    let from = prefix.chars().count() + 1;
    let mut params = Params(params.0.clone());
    let start = params.text(prefix);
    let sql = format!("WITH RECURSIVE f AS (
          (SELECT o.name, 1 AS n FROM files.objects o WHERE {wanted} AND strpos(substr(o.name, {from}), '/') > 0 ORDER BY o.name LIMIT 1)
          UNION ALL
          SELECT (SELECT o.name FROM files.objects o WHERE {wanted} AND strpos(substr(o.name, {from}), '/') > 0 AND o.name >= {start} || split_part(substr(f.name, {from}), '/', 1) || '0' ORDER BY o.name LIMIT 1), f.n + 1
          FROM f WHERE f.name IS NOT NULL AND f.n < {FOLDERS}
        ) SELECT {start} || split_part(substr(name, {from}), '/', 1) || '/' FROM f WHERE name IS NOT NULL");
    Ok(client.query(&sql, &params.refs()).await?.iter().map(|r| r.get(0)).collect())
}

#[derive(Deserialize)] pub struct Asked { #[serde(default)] prefix: String, #[serde(default)] cursor: String, limit: Option<i64> }
/// Every file below the prefix, page by page, and with the first page the folders right below it.
pub async fn files(State(files): State<Arc<Files>>, ctx: Ctx, Path(bucket): Path<String>, Query(asked): Query<Asked>) -> Result<Json<Value>> {
    let bucket = files.bucket(&bucket).await?;
    let limit = asked.limit.unwrap_or(100).clamp(1, 1000);
    if asked.prefix.len() > 1024 || asked.cursor.len() > 1024 || asked.prefix.contains('\0') || asked.cursor.contains('\0') { return Err(Error::invalid("The prefix or the cursor is not one a file could have.")); }
    let judge = Judge::new(&files.app, &ctx);
    judge.ever(&bucket, Action::List)?;
    let prefix = asked.prefix.trim_start_matches('/');
    let mut params = Params::default();
    let mut wanted = under(&bucket.name, prefix, &mut params);
    if let Where::If(sql) = judge.sql(&bucket, Action::List, "o", &mut params) { wanted = format!("{wanted} AND ({sql})"); }
    let client = files.app.db().await?;
    let prefixes = if asked.cursor.is_empty() { folders(&client, &wanted, prefix, &params).await? } else { vec![] };
    if !asked.cursor.is_empty() { wanted = format!("{wanted} AND o.name > {}", params.text(asked.cursor)); }
    let rows = client.query(&format!("SELECT {COLUMNS} FROM files.objects o WHERE {wanted} ORDER BY o.name LIMIT {}", limit + 1), &params.refs()).await?;
    let found: Vec<Object> = rows.iter().take(limit as usize).map(Object::from).collect();
    let cursor = if rows.len() as i64 > limit { found.last().map_or("", |o| &o.name) } else { "" };
    let shown: Vec<Value> = found.iter().map(|o| json!({"key": o.name, "size": o.size, "content_type": o.content_type, "modified": o.updated_at.timestamp(), "etag": o.etag, "url": files.url(&o.bucket, &o.name)})).collect();
    Ok(Json(json!({"files": shown, "prefixes": prefixes, "cursor": cursor})))
}
