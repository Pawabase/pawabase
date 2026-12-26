//! Links for people with no account. Each is written down, so it can be ended and is counted; its secret is not kept.

use std::sync::Arc;
use axum::{Json, extract::{Path, Query, State}, http::{HeaderMap, Method, StatusCode, header}, response::Response};
use chrono::{DateTime, Utc};
use kernel::{Admin, Error, Result, app::audit, crypto::{sha256, word}};
use serde::Deserialize;
use serde_json::{Value, json};
use tokio_postgres::Row;
use crate::{Files, names, object::{Asked, hidden, save}, serve::{Cache, How}};

type S = State<Arc<Files>>;
const COLUMNS: &str = "id, bucket, name, permissions, label, created_by, created_at, expires_at, revoked_at, hits, last_used_at";
fn describe(r: &Row) -> Value {
    let (expires, revoked): (DateTime<Utc>, Option<DateTime<Utc>>) = (r.get(7), r.get(8));
    let status = if revoked.is_some() { "revoked" } else if expires <= Utc::now() { "expired" } else { "active" };
    json!({"id": r.get::<_, String>(0), "bucket": r.get::<_, String>(1), "key": r.get::<_, String>(2), "permissions": r.get::<_, String>(3), "label": r.get::<_, String>(4), "created_by": r.get::<_, Option<String>>(5),
        "created_at": r.get::<_, DateTime<Utc>>(6), "expires_at": expires, "revoked_at": revoked, "status": status, "hits": r.get::<_, i64>(9), "last_used_at": r.get::<_, Option<DateTime<Utc>>>(10)})
}

#[derive(Deserialize)] #[serde(deny_unknown_fields)]
pub struct Wish { key: String, expires_in: Option<i64>, permissions: Option<String>, #[serde(default)] label: String }
pub async fn make(State(files): S, admin: Admin, Path(bucket): Path<String>, Json(wish): Json<Wish>) -> Result<(StatusCode, Json<Value>)> {
    names::file(&wish.key)?;
    let (lasts, permissions) = (wish.expires_in.unwrap_or(3600), wish.permissions.unwrap_or_else(|| "both".into()));
    if !(60..=31_536_000).contains(&lasts) { return Err(Error::invalid("A share link works for a minute to a year.")); }
    if !matches!(permissions.as_str(), "view" | "download" | "both") { return Err(Error::invalid("\"permissions\" is view, download or both.")); }
    if wish.label.len() > 200 { return Err(Error::invalid("The label is too long.")); }
    let mut client = files.app.db().await?;
    let tx = client.transaction().await?;
    if files.find(&tx, &bucket, &wish.key, "FOR SHARE").await?.is_none() { return Err(hidden()); }
    let (id, token) = (kernel::id(), format!("pbs_{}", word(32)));
    let sql = format!("INSERT INTO files.shares (id, bucket, name, hash, permissions, label, created_by, expires_at) VALUES ($1, $2, $3, $4, $5, $6, $7, now() + make_interval(secs => $8)) RETURNING {COLUMNS}");
    let row = tx.query_one(&sql, &[&id, &bucket, &wish.key, &sha256(&token), &permissions, &wish.label, &admin.actor(), &(lasts as f64)]).await?;
    audit(&tx, &admin, "files.share.created", &format!("{bucket}/{}", wish.key), json!({"share": id, "permissions": permissions, "expires_in": lasts})).await?;
    tx.commit().await?;
    let mut made = describe(&row);
    made["url"] = json!(format!("{}/storage/v1/share/{token}", files.app.settings.public_url));
    made["token"] = json!(token);
    Ok((StatusCode::CREATED, Json(made)))
}
#[derive(Deserialize)] pub struct Page { key: Option<String>, page: Option<i64>, per_page: Option<i64> }
pub async fn list(State(files): S, _: Admin, Path(bucket): Path<String>, Query(query): Query<Page>) -> Result<Json<Value>> {
    files.bucket(&bucket).await?;
    let (page, per_page) = (query.page.unwrap_or(1).clamp(1, 1_000_000), query.per_page.unwrap_or(50).clamp(1, 200));
    let sql = format!("SELECT {COLUMNS}, count(*) OVER () FROM files.shares WHERE bucket = $1 AND ($2::text IS NULL OR name = $2) ORDER BY created_at DESC, id DESC LIMIT $3 OFFSET $4");
    let rows = files.app.db().await?.query(&sql, &[&bucket, &query.key, &per_page, &((page - 1) * per_page)]).await?;
    Ok(Json(json!({"data": rows.iter().map(describe).collect::<Vec<_>>(), "page": page, "per_page": per_page, "total": rows.first().map_or(0, |r| r.get::<_, i64>(11))})))
}
pub async fn end(State(files): S, admin: Admin, Path((bucket, id)): Path<(String, String)>) -> Result<StatusCode> {
    let mut client = files.app.db().await?;
    let tx = client.transaction().await?;
    let row = tx.query_opt("UPDATE files.shares SET revoked_at = coalesce(revoked_at, now()) WHERE bucket = $1 AND id = $2 RETURNING name", &[&bucket, &id]).await?.ok_or_else(|| Error::not_found("There is no such share link."))?;
    audit(&tx, &admin, "files.share.ended", &format!("{bucket}/{}", row.get::<_, String>(0)), json!({"share": id})).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

pub async fn open(State(files): S, Path(token): Path<String>, Query(asked): Query<Asked>, method: Method, headers: HeaderMap) -> Result<Response> {
    let client = files.app.db().await?;
    let row = client.query_opt(&format!("SELECT {COLUMNS} FROM files.shares WHERE hash = $1"), &[&sha256(&token)]).await?.ok_or_else(|| Error::not_found("There is no such link."))?;
    let share = describe(&row);
    if share["status"] != "active" { return Err(Error::new(StatusCode::GONE, "link_ended", "This link does not work any more.")); }
    let mut save = save(asked.download);
    match share["permissions"].as_str() {
        Some("view") if save.is_some() => return Err(Error::forbidden("This link is for viewing only.")),
        Some("download") if save.is_none() => save = Some(String::new()),
        _ => {}
    }
    let object = files.find(&client, &row.get::<_, String>(1), &row.get::<_, String>(2), "").await?.ok_or_else(hidden)?;
    // a film is read in many parts; the first of them is someone opening it
    let first = headers.get(header::RANGE).and_then(|r| r.to_str().ok()).is_none_or(|r| r.trim().starts_with("bytes=0-"));
    if method == Method::GET && first { client.execute("UPDATE files.shares SET hits = hits + 1, last_used_at = now() WHERE id = $1", &[&row.get::<_, String>(0)]).await?; }
    drop(client);
    files.serve(&object, How { head: method == Method::HEAD, save, cache: Cache::Never }, &headers).await
}
