//! `/functions/v1/{name}`: calling a function.

use std::sync::Arc;
use axum::{Json, body::Body, extract::{Path, Request, State}, http::{HeaderMap, HeaderName, HeaderValue, StatusCode}, response::{IntoResponse, Response}};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use kernel::{App, Credential, Ctx, Error, Open, Result, crypto::sha256};
use serde::Deserialize;
use serde_json::json;
use crate::{queue::{self, Ask}, run::{Answer, Given, run}, state::{Access, Function, Named, of}, wire};

const MOST_BODY: usize = 6 << 20;
/// What is put off is kept in the database.
const MOST_QUEUED: usize = 1 << 20;

fn allow(ctx: &Ctx, function: &Function) -> Result<()> {
    if function.access == Access::Named(Named::Public) { return Ok(()); }
    if ctx.credential == Credential::None { return Err(Error::unauthorized("Send one of this project's API keys in the apikey header.").code("missing_api_key")); }
    if function.access == Access::Named(Named::Key) || ctx.is_service() { return Ok(()); }
    let caller = ctx.user()?;
    match &function.access { Access::Roles(roles) if !roles.iter().any(|role| caller.roles.contains(role)) => Err(Error::forbidden("You are not allowed to call this function.").code("wrong_role")), _ => Ok(()) }
}
/// The caller's headers, as the code gets them. A key that opens the whole project is not among them: code that logs its headers must not have it.
pub fn headers_for(ctx: &Ctx, headers: &HeaderMap) -> Vec<(String, String)> {
    let hidden = |name: &str, value: &str| match name {
        "host" | "forwarded" | "x-real-ip" | "x-pawabase-queue" => true,
        "apikey" => ctx.credential.is_service(),
        "authorization" => ctx.credential.is_service() || value.contains("pb_sk_"),
        _ => wire::is_hop(name) || name.starts_with("x-forwarded-"),
    };
    let mut kept: Vec<_> = headers.iter().filter_map(|(name, value)| Some((name.as_str().to_owned(), value.to_str().ok()?.to_owned()))).filter(|(name, value)| !hidden(name, value)).collect();
    kept.push(("x-forwarded-for".into(), ctx.ip.clone()));
    kept
}
pub fn respond(answer: Answer) -> Response {
    let mut response = Response::new(Body::from(answer.body));
    *response.status_mut() = StatusCode::from_u16(answer.status).unwrap_or(StatusCode::BAD_GATEWAY);
    let headers = response.headers_mut();
    for (name, value) in answer.headers { if let (Ok(name), Ok(value)) = (HeaderName::try_from(name), HeaderValue::from_bytes(&value)) { headers.append(name, value); } }
    headers.entry("x-content-type-options").or_insert(HeaderValue::from_static("nosniff"));
    // Studio and people's sessions live at the same address: a page made by a function runs apart from them, unless it says how itself
    let page = headers.get("content-type").and_then(|v| v.to_str().ok()).is_some_and(|kind| kind.contains("html") || kind.contains("xml"));
    if page { headers.entry("content-security-policy").or_insert(HeaderValue::from_static("sandbox allow-scripts allow-forms allow-popups allow-modals allow-downloads allow-top-navigation-by-user-activation")); }
    response
}

#[derive(Deserialize, Default)]
struct Later { queue: Option<String>, delay: Option<f64>, key: Option<String>, retries: Option<i32> }

pub async fn bare(state: State<Arc<App>>, ctx: Open, Path(name): Path<String>, request: Request) -> Result<Response> { call(state, ctx, name, request).await }
pub async fn deeper(state: State<Arc<App>>, ctx: Open, Path((name, _)): Path<(String, String)>, request: Request) -> Result<Response> { call(state, ctx, name, request).await }

async fn call(State(app): State<Arc<App>>, Open(ctx): Open, name: String, request: Request) -> Result<Response> {
    let functions = of(&app)?;
    let function = functions.find(&app, &name).await?;
    allow(&ctx, &function)?;
    let (parts, body) = request.into_parts();
    let later: Later = axum::extract::Query::try_from_uri(&parts.uri).map(|q| q.0).unwrap_or_default();
    let queued = parts.method == "POST" && (parts.headers.get("x-pawabase-queue").is_some_and(|v| v == "1") || later.queue.as_deref() == Some("1"));
    let most = if queued { MOST_QUEUED } else { MOST_BODY }.min(app.settings.max_body);
    let body = axum::body::to_bytes(body, most).await.map_err(|_| Error::new(StatusCode::PAYLOAD_TOO_LARGE, "too_large", format!("A function takes at most {} MB{}.", most >> 20, if queued { " when it is put off" } else { "" })))?;
    // as it was sent: what comes after the name is the function's own to read
    let path = parts.uri.path().splitn(5, '/').nth(4).map(|rest| format!("/{rest}")).unwrap_or_default();
    let query = parts.uri.query().map(str::to_owned);
    let headers = headers_for(&ctx, &parts.headers);

    if queued {
        if ctx.credential == Credential::None { return Err(Error::unauthorized("Send one of this project's API keys in the apikey header.").code("missing_api_key")); }
        functions.room(&app).await?;
        // one person's key must not stand in the way of another's
        let key = later.key.map(|key| match (&ctx.caller, ctx.is_service()) { (_, true) => key, (Some(caller), _) => format!("{}:{}", caller.id, sha256(&key)), (None, _) => format!("anyone:{}", sha256(&key)) });
        let headers: Vec<_> = headers.into_iter().filter(|(name, _)| !matches!(name.as_str(), "authorization" | "cookie" | "apikey")).collect();
        let request = json!({"method": "POST", "path": path, "query": query, "headers": headers, "body": match std::str::from_utf8(&body) { Ok(text) => json!({"text": text}), Err(_) => json!({"base64": B64.encode(&body)}) }, "ip": ctx.ip});
        let ask = Ask { delay: later.delay.unwrap_or(0.0), retries: later.retries, key, started_by: "call", depth: ctx.depth };
        return Ok((StatusCode::ACCEPTED, Json(queue::put(&app, &name, json!({"request": request, "caller": ctx.caller}), ask).await?)).into_response());
    }
    let (method, actor) = (parts.method.to_string(), ctx.actor().map(str::to_owned));
    let given = Given { method: method.clone(), headers, body, path: path.clone(), query, caller: ctx.caller, ip: ctx.ip, agent: ctx.agent, trigger: json!({"kind": "call"}), event: None, depth: ctx.depth, patient: false };
    let answer = run(&app, &functions, &function, None, given).await?;
    functions.history.add(&function, &method, if path.is_empty() { "/" } else { &path }, actor.as_deref(), &answer);
    Ok(respond(answer))
}
