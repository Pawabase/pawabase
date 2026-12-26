//! Studio's own language. Studio asks `/studio/api/<service>/…` and `/logs/v1/…`; this answers it from the project's own API and database.

mod files;
mod functions;
mod hooks;
mod jobs;
mod keep;
mod logs;
mod mail;
mod people;
mod policy;
mod project;
mod realtime;
mod sql;
mod tables;
mod shape;

use std::{collections::HashMap, sync::Arc};
use axum::{Json, Router, body::{Body, Bytes, to_bytes}, extract::{DefaultBodyLimit, OriginalUri, Path, Query, Request, State}, http::{HeaderMap, Method, StatusCode, header}, response::{IntoResponse, Response}, routing::{any, get, post}};
use futures::{StreamExt, stream::FuturesUnordered};
use kernel::{Admin, App, Credential, Ctx, Error, Open, Result};
use serde::Deserialize;
use serde_json::{Value, json};
use tower::ServiceExt;

pub const MIGRATIONS: kernel::db::Migrations = &[("studio/0001_studio", include_str!("../migrations/0001_studio.sql")), ("studio/0002_secrets", include_str!("../migrations/0002_secrets.sql"))];
const LARGEST: usize = 32 << 20;
pub type Asked = HashMap<String, String>;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/config.json", get(config)).route("/session", post(sign_in))
        .route("/studio/session", get(session_route)).route("/studio/api/batch", post(batch))
        .route("/studio/realtime/ticket", get(ticket))
        .route("/studio/api/object/{bucket}/{*key}", get(files::show).put(files::put).layer(DefaultBodyLimit::disable()))
        .route("/studio/api/avatar/{user}", axum::routing::put(files::avatar).layer(DefaultBodyLimit::max(10 << 20)))
        .route("/studio/api/platform/audit/export", get(audit_sheet))
        .route("/studio/api/{service}/{*path}", any(call)).route("/logs/v1/{*path}", get(log).patch(log_change))
}

/// Someone in Studio, and what they may reach through it.
#[derive(Clone)]
pub struct S { pub app: Arc<App>, pub ctx: Ctx }

/// What a call came to: a body, or a body with a status of its own.
pub enum Answer { Ok(Value), With(StatusCode, Value) }
impl From<Value> for Answer { fn from(v: Value) -> Self { Self::Ok(v) } }
impl Answer { fn parts(self) -> (StatusCode, Value) { match self { Self::Ok(v) => (StatusCode::OK, v), Self::With(s, v) => (s, v) } } }

impl S {
    pub async fn db(&self) -> Result<deadpool_postgres::Object> { self.app.db().await }
    /// The first column of every row, which the SQL made JSON.
    pub async fn rows(&self, sql: &str, with: &[&(dyn tokio_postgres::types::ToSql + Sync)]) -> Result<Vec<Value>> { Ok(self.db().await?.query(sql, with).await?.iter().map(|r| r.get(0)).collect()) }
    pub async fn row(&self, sql: &str, with: &[&(dyn tokio_postgres::types::ToSql + Sync)]) -> Result<Option<Value>> { Ok(self.db().await?.query_opt(sql, with).await?.map(|r| r.get(0))) }
    pub fn url(&self) -> &str { &self.app.settings.public_url }
    pub async fn audit(&self, action: &str, target: &str, details: Value) -> Result<()> { kernel::app::audit(&self.db().await?, &self.ctx, action, target, details).await }

    /// Asks the project's own API, as whoever is in Studio. It never leaves this program.
    pub async fn send(&self, method: Method, path: &str, headers: HeaderMap, body: Body) -> Result<Response> {
        let router = self.app.router.get().cloned().ok_or_else(|| Error::unavailable("The project is still starting."))?;
        let mut request = Request::builder().method(&method).uri(path).body(body).map_err(Error::internal)?;
        *request.headers_mut() = headers;
        request.extensions_mut().insert(Ctx { method: method.to_string(), path: path.split('?').next().unwrap_or(path).to_owned(), ..self.ctx.clone() });
        Ok(router.oneshot(request).await.unwrap_or_else(|never| match never {}))
    }
    pub async fn ask(&self, method: &str, path: &str, body: Option<Value>) -> Result<Value> {
        let mut headers = HeaderMap::new();
        headers.insert(header::CONTENT_TYPE, http::HeaderValue::from_static("application/json"));
        let body = body.map_or_else(Body::empty, |b| Body::from(b.to_string()));
        let answer = self.send(method.parse().map_err(Error::internal)?, path, headers, body).await?;
        let status = answer.status();
        let bytes = to_bytes(answer.into_body(), LARGEST).await.map_err(Error::internal)?;
        let value: Value = if bytes.is_empty() { Value::Null } else { serde_json::from_slice(&bytes).unwrap_or(Value::Null) };
        if status.is_success() { return Ok(value); }
        let mut error = Error::new(status, known(value["error"].as_str().unwrap_or_default()), value["message"].as_str().map_or_else(|| String::from_utf8_lossy(&bytes[..bytes.len().min(300)]).into_owned(), str::to_owned));
        error.details = value.get("details").cloned();
        Err(error)
    }
    pub async fn get(&self, path: &str) -> Result<Value> { self.ask("GET", path, None).await }
    /// Every page of a list.
    pub async fn all(&self, path: &str) -> Result<Vec<Value>> {
        let (mut found, joiner) = (Vec::new(), if path.contains('?') { '&' } else { '?' });
        for page in 1..=50 {
            let mut answer = self.get(&format!("{path}{joiner}page={page}&per_page=200")).await?;
            let data = match answer["data"].take() { Value::Array(data) => data, _ => break };
            let n = data.len();
            found.extend(data);
            if n < 200 { break; }
        }
        Ok(found)
    }
}
/// The codes Studio looks at; the rest of a refusal is in its words.
fn known(code: &str) -> &'static str {
    ["already_exists", "in_use", "not_found", "validation_failed", "sql_error", "unknown_field", "not_here_yet", "email_taken", "conflict", "forbidden", "try_again", "too_slow", "invalid_request"].into_iter().find(|k| *k == code).unwrap_or("refused")
}
pub fn text<'a>(v: &'a Value, name: &str) -> &'a str { v[name].as_str().unwrap_or_default() }
pub fn asked<'a>(q: &'a Asked, name: &str) -> Option<&'a str> { q.get(name).map(String::as_str).filter(|v| !v.is_empty()) }
pub fn number(q: &Asked, name: &str, or: i64, low: i64, high: i64) -> i64 { asked(q, name).and_then(|v| v.parse().ok()).unwrap_or(or).clamp(low, high) }
pub fn done() -> Result<Answer> { Ok(json!({"ok": true}).into()) }
pub fn nothing() -> Error { Error::not_found("There is nothing at this address.") }
pub fn encode(part: &str) -> String {
    let mut out = String::new();
    for b in part.bytes() { if b.is_ascii_alphanumeric() || b"-_.~".contains(&b) { out.push(b as char); } else { out += &format!("%{b:02X}"); } }
    out
}

async fn name(app: &App) -> Result<String> { Ok(app.setting("project").await?.map(|p| text(&p, "name").to_owned()).filter(|n| !n.is_empty()).unwrap_or_else(|| "Pawabase".into())) }
/// An address of this server as the browser that asked knows it.
fn origin(app: &App) -> String { app.settings.public_url.clone() }

async fn config(State(app): State<Arc<App>>) -> Result<Json<Value>> { Ok(Json(json!({"mode": "self-hosted", "project": name(&app).await?, "apiUrl": origin(&app)}))) }

#[derive(Deserialize)] struct SignIn { password: String, #[serde(default)] email: Option<String> }
/// Studio asks for a password alone: it is the admin's whose it is.
async fn sign_in(State(app): State<Arc<App>>, ctx: Open, Json(sent): Json<SignIn>) -> Result<Response> {
    let emails: Vec<String> = match sent.email { Some(email) => vec![email], None => app.db().await?.query("SELECT email FROM auth.admins ORDER BY created_at LIMIT 5", &[]).await?.iter().map(|r| r.get(0)).collect() };
    if emails.is_empty() { return Ok((StatusCode::CONFLICT, Json(json!({"error": "no_admin", "message": "Nobody can use Studio yet. Set ADMIN_EMAIL and ADMIN_PASSWORD, and start the server again."}))).into_response()); }
    let s = S { app: app.clone(), ctx: ctx.0 };
    let mut last = None;
    for email in emails {
        match s.ask("POST", "/auth/v1/studio/token", Some(json!({"email": email, "password": sent.password}))).await {
            Ok(made) => return Ok(Json(json!({"token": made["access_token"], "expires_in": made["expires_in"], "api_url": origin(&app), "project": {"name": name(&app).await?}, "admin": made["admin"]})).into_response()),
            Err(error) => { let stop = error.status == StatusCode::TOO_MANY_REQUESTS; last = Some(error); if stop { break; } }
        }
    }
    let slow = last.is_some_and(|e| e.status == StatusCode::TOO_MANY_REQUESTS);
    Ok(if slow { (StatusCode::TOO_MANY_REQUESTS, Json(json!({"error": "slow_down", "message": "Too many tries. Wait a minute."}))) } else { (StatusCode::UNAUTHORIZED, Json(json!({"error": "wrong_password", "message": "That password is not right."}))) }.into_response())
}
async fn session(s: &S) -> Result<Value> {
    let name = name(&s.app).await?;
    Ok(json!({"runtime": {"name": name, "app_env": "production", "project": {"id": "local", "name": name, "slug": "local", "status": "active", "limits": {}}}, "engine": {"engine": "postgres", "needs_postgres": [], "off": []},
        "plan": null, "confined": true, "runtime_name": name, "gateway_url": origin(&s.app)}))
}
async fn session_route(State(app): State<Arc<App>>, ctx: Admin) -> Result<Json<Value>> { Ok(Json(session(&S { app, ctx: ctx.0 }).await?)) }
async fn ticket(ctx: Admin, headers: HeaderMap) -> Result<Json<Value>> {
    // Studio's token is what opens its socket too
    let token = headers.get("apikey").and_then(|v| v.to_str().ok()).ok_or_else(|| Error::unauthorized("Sign in first."))?;
    let _ = ctx;
    Ok(Json(json!({"ticket": token})))
}

async fn log(State(app): State<Arc<App>>, ctx: Admin, Path(path): Path<String>, Query(q): Query<Asked>) -> Result<Json<Value>> { Ok(Json(logs::read(&S { app, ctx: ctx.0 }, &path, &q).await?)) }
async fn log_change(State(app): State<Arc<App>>, ctx: Admin, Path(path): Path<String>, Json(body): Json<Value>) -> Result<Json<Value>> { Ok(Json(logs::change(&S { app, ctx: ctx.0 }, &path, &body).await?)) }
/// The audit log for a spreadsheet.
async fn audit_sheet(State(app): State<Arc<App>>, ctx: Admin) -> Result<Response> {
    // a cell that starts like a formula would be run as one
    let cell = |v: &Value| { let v = v.as_str().map_or_else(|| if v.is_null() { String::new() } else { v.to_string() }, str::to_owned); let safe = if v.starts_with(['=', '+', '-', '@', '\t', '\r']) { format!("'{v}") } else { v }; format!("\"{}\"", safe.replace('"', "\"\"")) };
    let mut sheet = String::from("when,who,change,what,address,details\n");
    for row in project::audits(&S { app, ctx: ctx.0 }, 10_000).await? { sheet += &(["created_at", "actor", "action", "target", "ip", "details"].map(|c| cell(&row[c])).join(",") + "\n"); }
    Ok(([(header::CONTENT_TYPE, "text/csv; charset=utf-8"), (header::CONTENT_DISPOSITION, "attachment; filename=\"audit.csv\"")], sheet).into_response())
}
async fn call(State(app): State<Arc<App>>, ctx: Admin, method: Method, OriginalUri(uri): OriginalUri, Query(q): Query<Asked>, body: Bytes) -> Result<Response> {
    let body = if body.is_empty() { json!({}) } else { serde_json::from_slice(&body).map_err(|e| Error::invalid(format!("That is not JSON: {e}.")))? };
    let (status, body) = answer(&S { app, ctx: ctx.0 }, method.as_str(), uri.path(), &q, body).await?.parts();
    Ok((status, Json(body)).into_response())
}
async fn answer(s: &S, method: &str, path: &str, q: &Asked, body: Value) -> Result<Answer> {
    if path == "/studio/session" { return Ok(session(s).await?.into()); }
    if let Some(rest) = path.strip_prefix("/logs/v1/") { return Ok(logs::read(s, rest, q).await?.into()); }
    let rest = path.strip_prefix("/studio/api/").ok_or_else(nothing)?;
    let parts: Vec<String> = rest.split('/').map(decode).collect();
    let p: Vec<&str> = parts.iter().skip(1).map(String::as_str).collect();
    let first = p.first().copied().unwrap_or_default();
    match parts[0].as_str() {
        "auth" => people::answer(s, method, &p, q, body).await,
        "realtime" => realtime::live(s, method, &p, q, body).await,
        "platform" => match first {
            "resources" | "schema" => tables::answer(s, method, &p, q, body).await,
            "database" => sql::answer(s, method, &p, q, body).await,
            "policies" => policy::answer(s, method, &p, body).await,
            "buckets" | "storage-insights" => files::answer(s, method, &p, q, body).await,
            "functions" | "function-values" | "function-events" | "function-jobs" | "triggers" => functions::answer(s, method, &p, q, body).await,
            "webhooks" | "webhook-deliveries" | "incoming-webhooks" | "received-webhooks" => hooks::answer(s, method, &p, q, body).await,
            "realtime-channels" => realtime::rules(s, method, &p, body).await,
            "mail" | "mail-templates" => mail::answer(s, method, &p, q, body).await,
            "schemas" | "dashboards" => keep::answer(s, method, &p, body).await,
            _ => project::answer(s, method, &p, q, body).await,
        },
        _ => Err(nothing()),
    }
}
fn decode(part: &str) -> String {
    let (bytes, mut out, mut i) = (part.as_bytes(), Vec::new(), 0);
    while i < bytes.len() {
        if bytes[i] == b'%' && let Some(b) = part.get(i + 1..i + 3).and_then(|h| u8::from_str_radix(h, 16).ok()) { out.push(b); i += 3; } else { out.push(bytes[i]); i += 1; }
    }
    String::from_utf8_lossy(&out).into_owned()
}

#[derive(Deserialize)] struct Batch { calls: Vec<String> }
/// Many questions in one request. Each answer is sent as soon as it is there.
async fn batch(State(app): State<Arc<App>>, ctx: Admin, Json(sent): Json<Batch>) -> Result<Response> {
    if sent.calls.len() > 40 { return Err(Error::invalid("At most 40 questions at once.")); }
    let s = S { app, ctx: ctx.0 };
    let work: FuturesUnordered<_> = sent.calls.into_iter().enumerate().map(|(id, address)| { let s = s.clone(); async move {
        let url = reqwest_url(&address);
        let (status, body) = match url {
            Some((path, q)) => match answer(&s, "GET", &path, &q, json!({})).await { Ok(a) => a.parts(), Err(e) => (e.status, json!({"error": e.code, "message": e.message})) },
            None => (StatusCode::BAD_REQUEST, json!({"message": "That is not an address."})),
        };
        Ok::<_, std::convert::Infallible>(format!("{}\n", json!({"id": id, "status": status.as_u16(), "body": body})))
    } }).collect();
    Ok(([(header::CONTENT_TYPE, "application/x-ndjson"), (header::CACHE_CONTROL, "no-store")], Body::from_stream(work.map(|line| line))).into_response())
}
fn reqwest_url(address: &str) -> Option<(String, Asked)> {
    let uri: http::Uri = address.parse().ok()?;
    let q = Query::<Asked>::try_from_uri(&uri).map(|q| q.0).unwrap_or_default();
    Some((uri.path().to_owned(), q))
}
/// Studio's own credential, for what it does by itself.
#[allow(dead_code)] fn is_studio(ctx: &Ctx) -> bool { matches!(ctx.credential, Credential::Studio { .. }) }
/// Something the pages offer that this server does not do yet. Said, not pretended.
pub fn later(what: &str) -> Error { Error::new(StatusCode::NOT_IMPLEMENTED, "not_here_yet", format!("{what} is not in this version of the server yet.")) }
