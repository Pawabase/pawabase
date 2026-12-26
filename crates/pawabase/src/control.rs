//! `/control/v1`: the project itself. Its keys, settings, request log and what happened.

use std::{collections::HashMap, sync::Arc};
use axum::{Json, Router, extract::{Path, Query, State}, http::StatusCode, routing::{delete, get}};
use chrono::{DateTime, Utc};
use kernel::{Admin, App, Error, Result, app::{Changed, audit}, keys::Keys};
use serde::Deserialize;
use serde_json::{Value, json};
use crate::edge::{Origins, project};

pub const MIGRATIONS: kernel::db::Migrations = &[("control/0001_control", include_str!("../migrations/0001_control.sql")), ("control/0002_numbers", include_str!("../migrations/0002_numbers.sql"))];
const VERSION: &str = env!("CARGO_PKG_VERSION");
type Asked = Query<HashMap<String, String>>;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/healthz", get(|| async { "ok" }))
        .route("/control/v1/status", get(status))
        .route("/control/v1/overview", get(overview))
        .route("/control/v1/logs", get(logs))
        .route("/control/v1/keys", get(keys).post(make_key))
        .route("/control/v1/keys/{id}", delete(revoke_key))
        .route("/control/v1/audit", get(audits))
        .route("/control/v1/events", get(events))
        .route("/control/v1/settings", get(settings).patch(change_settings))
}
async fn status(State(app): State<Arc<App>>) -> Result<Json<Value>> { app.db().await?.simple_query("SELECT 1").await?; Ok(Json(json!({"status": "ok", "version": VERSION}))) }

/// The other parts' tables, only to count them.
async fn count(client: &deadpool_postgres::Object, table: &str, what: &str) -> Result<i64> {
    let there: bool = client.query_one("SELECT to_regclass($1) IS NOT NULL", &[&table]).await?.get(0);
    if there { Ok(client.query_one(&format!("SELECT ({what})::bigint FROM {table}"), &[]).await?.get(0)) } else { Ok(0) }
}
async fn overview(State(app): State<Arc<App>>, _: Admin) -> Result<Json<Value>> {
    let (files, bytes) = files::totals(&app).await?;
    let client = app.db().await?;
    let db = client.query_one("SELECT pg_database_size(current_database())::bigint, (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database())::bigint", &[]).await?;
    let jobs = client.query_one("SELECT count(*) FILTER (WHERE state = 'waiting'), count(*) FILTER (WHERE state = 'running'), (SELECT count(*) FROM pb.jobs WHERE finished_at >= date_trunc('day', now()) AND state = 'failed') FROM pb.jobs WHERE state IN ('waiting', 'running')", &[]).await?;
    let minutes = client.query("SELECT m, coalesce(c.count, 0), coalesce(c.errors, 0), coalesce(c.ms / nullif(c.count, 0), 0) FROM generate_series(date_trunc('minute', now()) - interval '59 minutes', date_trunc('minute', now()), interval '1 minute') m LEFT JOIN control.minutes c ON c.minute = m ORDER BY m", &[]).await?;
    Ok(Json(json!({
        "version": VERSION, "name": project(&app).await?.name,
        "database": {"bytes": db.get::<_, i64>(0), "connections": db.get::<_, i64>(1), "tables": app.catalog().tables.len()},
        "users": count(&client, "auth.users", "count(*)").await?, "functions": count(&client, "fn.functions", "count(*)").await?,
        "files": {"count": files, "bytes": bytes},
        "jobs": {"waiting": jobs.get::<_, i64>(0), "running": jobs.get::<_, i64>(1), "failed_today": jobs.get::<_, i64>(2)},
        "requests": minutes.iter().map(|r| json!({"minute": r.get::<_, DateTime<Utc>>(0), "count": r.get::<_, i64>(1), "errors": r.get::<_, i64>(2), "ms": r.get::<_, i64>(3)})).collect::<Vec<_>>(),
    })))
}
fn word<'a>(query: &'a HashMap<String, String>, name: &str) -> Option<&'a str> { query.get(name).map(String::as_str).filter(|v| !v.is_empty()) }
fn number(query: &HashMap<String, String>, name: &str, or: i64, most: i64) -> i64 { word(query, name).and_then(|v| v.parse().ok()).unwrap_or(or).clamp(1, most) }

async fn logs(State(app): State<Arc<App>>, _: Admin, Query(q): Asked) -> Result<Json<Value>> {
    let limit = number(&q, "limit", 50, 200);
    let before = word(&q, "before").and_then(|v| v.parse::<i64>().ok());
    let since = word(&q, "since").map(|v| v.parse::<DateTime<Utc>>().map_err(|_| Error::invalid("since is a time, such as 2026-01-31T08:00:00Z."))).transpose()?;
    // 404, or 4xx
    let status = word(&q, "status").map(|s| match s.len() { 3 if s.ends_with("xx") => s[..1].parse::<i32>().map(|n| (n * 100, n * 100 + 99)), _ => s.parse().map(|n| (n, n)) }.map_err(|_| Error::invalid("status is a number, or 4xx."))).transpose()?;
    let least = match word(&q, "level") { Some("error") => 500, Some("warning") => 400, _ => 0 };
    let (low, high) = status.unwrap_or((0, 999));
    let rows = app.db().await?.query("SELECT id, at, method, path, status, ms, ip, actor, error, service, request, agent FROM control.requests
        WHERE ($1::bigint IS NULL OR id < $1) AND ($2::timestamptz IS NULL OR at >= $2) AND status BETWEEN $3 AND $4 AND status >= $5 AND ($6::text IS NULL OR service = $6) AND ($7::text IS NULL OR method = upper($7))
          AND ($8::text IS NULL OR position(lower($8) IN lower(path || ' ' || coalesce(actor, '') || ' ' || coalesce(ip, '') || ' ' || coalesce(error, '') || ' ' || request)) > 0) ORDER BY id DESC LIMIT $9",
        &[&before, &since, &low, &high, &least, &word(&q, "service"), &word(&q, "method"), &word(&q, "q"), &limit]).await?;
    let data: Vec<Value> = rows.iter().map(|r| json!({"id": r.get::<_, i64>(0).to_string(), "at": r.get::<_, DateTime<Utc>>(1), "method": r.get::<_, String>(2), "path": r.get::<_, String>(3), "status": r.get::<_, i32>(4), "ms": r.get::<_, i32>(5),
        "ip": r.get::<_, Option<String>>(6), "actor": r.get::<_, Option<String>>(7), "error": r.get::<_, Option<String>>(8), "service": r.get::<_, String>(9), "request": r.get::<_, String>(10), "agent": r.get::<_, Option<String>>(11)})).collect();
    let next = if data.len() as i64 == limit { data.last().map(|l| l["id"].clone()) } else { None };
    Ok(Json(json!({"data": data, "next": next})))
}

async fn keys(State(app): State<Arc<App>>, _: Admin) -> Result<Json<Value>> {
    let rows = app.db().await?.query("SELECT id, name, kind, shown, created_at, created_by FROM pb.api_keys WHERE revoked_at IS NULL ORDER BY created_at DESC LIMIT 500", &[]).await?;
    Ok(Json(json!({"data": rows.iter().map(|r| json!({"id": r.get::<_, String>(0), "name": r.get::<_, String>(1), "kind": r.get::<_, String>(2), "shown": r.get::<_, String>(3), "created_at": r.get::<_, DateTime<Utc>>(4), "created_by": r.get::<_, Option<String>>(5)})).collect::<Vec<_>>()})))
}
#[derive(Deserialize)] struct NewKey { name: String, kind: String }
async fn make_key(State(app): State<Arc<App>>, ctx: Admin, Json(body): Json<NewKey>) -> Result<(StatusCode, Json<Value>)> {
    let name = body.name.trim();
    if name.is_empty() || name.chars().count() > 100 { return Err(Error::invalid("A key needs a name of up to 100 letters.")); }
    if !matches!(body.kind.as_str(), "publishable" | "secret") { return Err(Error::invalid("A key is publishable or secret.")); }
    let client = app.db().await?;
    let (id, key) = Keys::make(&client, name, &body.kind, ctx.actor()).await?;
    app.changed(Changed::Keys).await?;
    audit(&client, &ctx, "key.created", name, json!({"kind": body.kind})).await?;
    let shown: String = client.query_one("SELECT shown FROM pb.api_keys WHERE id = $1", &[&id]).await?.get(0);
    Ok((StatusCode::CREATED, Json(json!({"id": id, "name": name, "kind": body.kind, "shown": shown, "key": key, "created_at": Utc::now(), "created_by": ctx.actor()}))))
}
async fn revoke_key(State(app): State<Arc<App>>, ctx: Admin, Path(id): Path<String>) -> Result<StatusCode> {
    let client = app.db().await?;
    let row = client.query_opt("UPDATE pb.api_keys SET revoked_at = now() WHERE id = $1 AND revoked_at IS NULL RETURNING name", &[&id]).await?.ok_or_else(|| Error::not_found("There is no such key."))?;
    app.changed(Changed::Keys).await?;
    audit(&client, &ctx, "key.revoked", row.get(0), json!({})).await?;
    Ok(StatusCode::NO_CONTENT)
}

async fn audits(State(app): State<Arc<App>>, _: Admin, Query(q): Asked) -> Result<Json<Value>> {
    let (page, per_page) = (number(&q, "page", 1, 100_000), number(&q, "per_page", 25, 200));
    let rows = app.db().await?.query("SELECT id, at, actor, action, target, details, ip, count(*) OVER () FROM pb.audit WHERE ($1::text IS NULL OR action LIKE $1 || '%') AND ($2::text IS NULL OR position(lower($2) IN lower(coalesce(actor, ''))) > 0)
        AND ($3::text IS NULL OR position(lower($3) IN lower(target || ' ' || action)) > 0) ORDER BY id DESC LIMIT $4 OFFSET $5", &[&word(&q, "action"), &word(&q, "actor"), &word(&q, "q"), &per_page, &((page - 1) * per_page)]).await?;
    Ok(Json(json!({"data": rows.iter().map(|r| json!({"id": r.get::<_, i64>(0), "at": r.get::<_, DateTime<Utc>>(1), "actor": r.get::<_, Option<String>>(2), "action": r.get::<_, String>(3), "target": r.get::<_, String>(4), "details": r.get::<_, Value>(5), "ip": r.get::<_, Option<String>>(6)})).collect::<Vec<_>>(),
        "page": page, "per_page": per_page, "total": rows.first().map_or(0, |r| r.get::<_, i64>(7))})))
}
async fn events(State(app): State<Arc<App>>, _: Admin, Query(q): Asked) -> Result<Json<Value>> {
    let limit = number(&q, "limit", 50, 200);
    let before = word(&q, "before").and_then(|v| v.parse::<i64>().ok());
    // `orders.*`, or one by its whole name
    let (exact, prefix) = match word(&q, "type") { Some(t) => match t.strip_suffix('*') { Some(p) => (None, Some(p)), None => (Some(t), None) }, None => (None, None) };
    let rows = app.db().await?.query("SELECT seq, id, type, data, actor, created_at, sent_at FROM pb.events WHERE ($1::bigint IS NULL OR seq < $1) AND ($2::text IS NULL OR type = $2) AND ($3::text IS NULL OR starts_with(type, $3)) ORDER BY seq DESC LIMIT $4", &[&before, &exact, &prefix, &limit]).await?;
    let next = if rows.len() as i64 == limit { rows.last().map(|r| r.get::<_, i64>(0).to_string()) } else { None };
    Ok(Json(json!({"data": rows.iter().map(|r| json!({"id": r.get::<_, String>(1), "type": r.get::<_, String>(2), "data": r.get::<_, Value>(3), "actor": r.get::<_, Option<String>>(4), "at": r.get::<_, DateTime<Utc>>(5), "sent_at": r.get::<_, Option<DateTime<Utc>>>(6)})).collect::<Vec<_>>(), "next": next})))
}

async fn settings(State(app): State<Arc<App>>, _: Admin) -> Result<Json<Value>> { let p = project(&app).await?; Ok(Json(json!({"name": p.name, "allowed_origins": p.allowed_origins, "public_url": app.settings.public_url}))) }
#[derive(Deserialize)] struct Change { name: Option<String>, allowed_origins: Option<Vec<String>> }
async fn change_settings(State(app): State<Arc<App>>, ctx: Admin, Json(body): Json<Change>) -> Result<Json<Value>> {
    let mut p = project(&app).await?;
    if let Some(name) = body.name { p.name = name.trim().chars().take(100).collect(); }
    if let Some(origins) = body.allowed_origins {
        if origins.len() > 100 { return Err(Error::invalid("At most 100 websites.")); }
        p.allowed_origins = origins.iter().map(|o| o.trim().trim_end_matches('/').to_owned()).filter(|o| !o.is_empty()).collect();
        if let Some(bad) = p.allowed_origins.iter().find(|o| *o != "*" && !(o.starts_with("https://") || o.starts_with("http://")) || o.matches('/').count() > 2) { return Err(Error::invalid(format!("\"{bad}\" is not a website's address, such as https://example.com."))); }
    }
    app.set_setting("project", &serde_json::to_value(&p).map_err(Error::internal)?).await?;
    if let Some(origins) = app.shared::<Origins>() { origins.read(&app).await?; }
    app.tell("project").await?;
    audit(&app.db().await?, &ctx, "settings.changed", "project", serde_json::to_value(&p).map_err(Error::internal)?).await?;
    settings(State(app), ctx).await
}
