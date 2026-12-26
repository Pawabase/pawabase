//! Where a running function asks for things: `pawabase`, `admin`, `can`, `sql`, `cache`, `emit`, `queue` (runner/src/context.js).
//!
//! Every call has a word of its own that stops working when it ends, and what that word opens is decided here: the code holds no key and no password.

use std::sync::Arc;
use axum::{Json, Router, body::{Body, to_bytes}, extract::Request, http::{HeaderMap, StatusCode, request::Parts}, response::{IntoResponse, Response}};
use kernel::{App, Credential, Ctx, Error, Result, caller::policy_context, events::Events, policy::Cond};
use serde::{Deserialize, de::DeserializeOwned};
use serde_json::{Value, json};
use tower::ServiceExt;
use crate::{names, queue::{self, Ask}, state::{Call, Functions, of}, wire};

/// The parts of the project's API a function may use. Managing the project (tables, keys, settings) is not a function's to do.
const SERVICES: [&str; 4] = ["/rest/v1/", "/auth/v1/", "/storage/v1/", "/realtime/v1/"];
/// The one part of managing an app's own code often does: its users.
const USERS: &str = "/auth/v1/manage/users";
const PASSED: [&str; 12] = ["content-type", "accept", "prefer", "range", "idempotency-key", "x-request-id", "x-upsert", "if-match", "if-none-match", "cache-control", "content-disposition", "accept-language"];
const LARGEST_EVENT: usize = 256 << 10;

/// Answers the functions process, on a socket only this user of the machine can open.
pub fn serve(app: Arc<App>, functions: &Functions) -> anyhow::Result<()> {
    let listener = tokio::net::UnixListener::bind(functions.runtime.core())?;
    let router = Router::new().fallback(move |request: Request| { let app = app.clone(); async move { answer(&app, request).await.unwrap_or_else(IntoResponse::into_response) } });
    tokio::spawn(async move { if let Err(error) = axum::serve(listener, router).await { tracing::error!(%error, "functions cannot reach the project any more"); } });
    Ok(())
}
async fn answer(app: &Arc<App>, request: Request) -> Result<Response> {
    let functions = of(app)?;
    let (parts, body) = request.into_parts();
    let said = |name: &str| parts.headers.get(name).and_then(|v| v.to_str().ok()).unwrap_or_default();
    if !functions.runtime.knows(said(wire::WORD)) { return Err(Error::forbidden("Only the functions process may ask here.")); }
    let call = functions.call(said(wire::CALL))?;
    let path = parts.uri.path().to_owned();
    if let Some(to) = path.strip_prefix("/caller/") { return forward(app, &call, &parts, body, to, false).await; }
    if let Some(to) = path.strip_prefix("/admin/") { return forward(app, &call, &parts, body, to, true).await; }
    let body = to_bytes(body, wire::LARGEST).await.map_err(|_| Error::invalid("That is too large."))?;
    Ok(Json(match path.as_str() {
        "/can" => can(app, &call, read(&body)?)?,
        "/sql" => sql(app, &call, read(&body)?).await?,
        "/cache" => json!({"value": cache(&functions, read(&body)?)?}),
        "/emit" => emit(app, &call, read(&body)?).await?,
        "/queue" => put_off(app, &functions, &call, read(&body)?).await?,
        _ => return Err(Error::not_found("There is nothing here.")),
    }).into_response())
}
fn read<T: DeserializeOwned>(body: &[u8]) -> Result<T> { serde_json::from_slice(body).map_err(|e| Error::invalid(format!("That could not be read: {e}"))) }
fn turned_off(what: &str) -> Error { Error::forbidden(format!("{what} is off for this function. Turn it on in the function's settings.")).code("not_allowed") }

/// Whether a function may use an address of the project's API.
fn allowed(path: &str, admin: bool) -> bool {
    let plain = path.to_ascii_lowercase();
    let users = admin && (path == USERS || path.strip_prefix(USERS).is_some_and(|rest| rest.starts_with('/')));
    let climbs = plain.contains("%2e") || plain.contains("%2f") || plain.split('/').any(|part| part == "." || part == "..");
    // managing always comes first: /<part>/v1/manage/…
    let part = plain.split('/').nth(3);
    SERVICES.iter().any(|service| path.starts_with(service)) && !climbs && (users || !matches!(part, Some("manage" | "studio" | "")))
}
/// Passes a request on, as whoever called the function or, with `admin`, past every policy. It never leaves this program.
async fn forward(app: &Arc<App>, call: &Call, parts: &Parts, body: Body, to: &str, admin: bool) -> Result<Response> {
    if admin && !call.admin { return Err(turned_off("admin")); }
    let path = format!("/{to}");
    if !allowed(&path, admin) { return Err(Error::forbidden(format!("A function cannot use {path}.")).code("not_allowed")); }
    let router = app.router.get().cloned().ok_or_else(|| Error::unavailable("The project is still starting."))?;
    let uri = match parts.uri.query() { Some(query) => format!("{path}?{query}"), None => path.clone() };
    let mut request = Request::builder().method(&parts.method).uri(uri).body(body).map_err(Error::internal)?;
    *request.headers_mut() = PASSED.iter().filter_map(|name| Some((name.parse().ok()?, parts.headers.get(*name)?.clone()))).collect::<HeaderMap>();
    let credential = if admin { Credential::Secret { id: format!("function:{}", call.function) } } else { Credential::Function { name: call.function.clone() } };
    request.extensions_mut().insert(Ctx { credential, caller: if admin { None } else { call.caller.clone() }, ip: call.ip.clone(), agent: call.agent.clone(), method: parts.method.to_string(), path, depth: call.depth + 1, values: app.keys().values.clone() });
    let (mut answer, body) = router.oneshot(request).await.unwrap_or_else(|never| match never {}).into_parts();
    for name in ["connection", "transfer-encoding", "content-length", "date", "server"] { answer.headers.remove(name); }
    let body = to_bytes(body, wire::LARGEST).await.map_err(|_| Error::new(StatusCode::BAD_GATEWAY, "too_large", "The project's answer is too large for a function. Ask for less."))?;
    Ok(Response::from_parts(answer, Body::from(body)))
}

#[derive(Deserialize)] struct Can { policy: Value, record: Option<Value> }
/// Decided with the same policies the data API uses, about whoever called.
fn can(app: &App, call: &Call, asked: Can) -> Result<Value> {
    let mut context = policy_context(call.caller.as_ref(), &Credential::Function { name: call.function.clone() }, json!({"ip": call.ip}), &app.keys().values);
    if let Some(record) = asked.record { context["input"] = record.clone(); context["record"] = record; }
    Ok(json!({"allowed": Cond::read(&asked.policy)?.evaluate(&context, &app.catalog().policies)?}))
}

#[derive(Deserialize)] struct Sql { text: String, #[serde(default)] params: Vec<Value> }
async fn sql(app: &App, call: &Call, asked: Sql) -> Result<Value> {
    if !call.sql { return Err(turned_off("sql")); }
    crate::sql::run(app, &asked.text, asked.params, &json!({"actor": call.actor(), "depth": call.depth + 1}).to_string()).await
}

#[derive(Deserialize)]
#[serde(tag = "do", rename_all = "lowercase")]
enum Cache { Get { key: String }, Delete { key: String }, Set { key: String, value: Value, ttl: Option<f64> }, Increment { key: String, by: Option<i64>, ttl: Option<f64> } }
fn cache(functions: &Functions, asked: Cache) -> Result<Value> {
    let key = |key: String| if key.is_empty() || key.len() > 500 { Err(Error::invalid("A key in the cache has 1 to 500 characters.")) } else { Ok(key) };
    let seconds = |ttl: Option<f64>| ttl.map(|t| t.ceil().max(1.0) as u64);
    Ok(match asked {
        Cache::Get { key } => functions.cache.get(&key),
        Cache::Delete { key } => { functions.cache.delete(&key); Value::Null }
        Cache::Set { key: k, value, ttl } => { functions.cache.set(key(k)?, value, seconds(ttl))?; Value::Null }
        Cache::Increment { key: k, by, ttl } => functions.cache.increment(key(k)?, by.unwrap_or(1), seconds(ttl))?,
    })
}

#[derive(Deserialize)] struct Emit { r#type: String, #[serde(default)] data: Value }
async fn emit(app: &App, call: &Call, asked: Emit) -> Result<Value> {
    names::event(&asked.r#type)?;
    if asked.data.to_string().len() > LARGEST_EVENT { return Err(Error::invalid("An event holds at most 256 KB.").code("too_large")); }
    let id = Events::emit(&app.db().await?, &asked.r#type, &asked.data, Some(&call.actor()), call.depth + 1).await?;
    app.events.wake();
    Ok(json!({"id": id}))
}

#[derive(Deserialize)] struct Queue { name: String, #[serde(default)] data: Value, #[serde(default)] delay: f64, retries: Option<i32>, key: Option<String> }
async fn put_off(app: &App, functions: &Functions, call: &Call, asked: Queue) -> Result<Value> {
    functions.find(app, &asked.name).await?;
    functions.room(app).await?;
    let ask = Ask { delay: asked.delay, retries: asked.retries, key: asked.key, started_by: "queue", depth: call.depth };
    queue::put(app, &asked.name, json!({"data": asked.data}), ask).await
}

#[cfg(test)]
mod tests {
    #[test]
    fn a_function_cannot_manage_the_project() {
        for (path, admin, yes) in [("/rest/v1/tasks", false, true), ("/auth/v1/user", false, true), ("/storage/v1/a/manage.png", false, true), ("/auth/v1/manage/users", true, true), ("/auth/v1/manage/users/1", true, true),
            ("/auth/v1/manage/users", false, false), ("/auth/v1/manage/admins", true, false), ("/auth/v1/manage/usersx", true, false), ("/auth/v1/manage/users/../admins", true, false), ("/auth/v1/manage/users/%2e%2e/admins", true, false),
            ("/rest/v1/manage/sql", true, false), ("/rest/v1/Manage/sql", true, false), ("/control/v1/keys", true, false), ("/functions/v1/manage/values", true, false), ("/auth/v1/studio/refresh", true, false), ("/rest/v1", true, false)] {
            assert_eq!(super::allowed(path, admin), yes, "{path} {admin}");
        }
    }
}
