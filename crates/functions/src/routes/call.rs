//! `/functions/v1/{name}`: calling a function.

use std::sync::Arc;

use axum::Json;
use axum::extract::{Path, Request, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use base64::Engine;
use base64::engine::general_purpose::STANDARD as B64;
use bytes::Bytes;
use kernel::crypto::sha256;
use kernel::{App, Credential, Ctx, Error, Open, Result};
use serde::Deserialize;
use serde_json::json;

use crate::execution::Given;
use crate::execution::access::allow;
use crate::execution::headers::{headers_for, respond};
use crate::execution::run;
use crate::queue;
use crate::queue::Ask;
use crate::state::{Functions, of};

/// The largest body of a call someone waits for.
const MOST_BODY: usize = 6 << 20;

/// What is put off is kept in the database.
const MOST_QUEUED: usize = 1 << 20;

/// What the query may say about putting a call off.
#[derive(Deserialize, Default)]
struct Later {
    queue: Option<String>,
    delay: Option<f64>,
    key: Option<String>,
    retries: Option<i32>,
}
/// Calls a function at its own address.
pub async fn bare(
    state: State<Arc<App>>,
    ctx: Open,
    Path(name): Path<String>,
    request: Request,
) -> Result<Response> {
    call(state, ctx, name, request).await
}
/// Calls a function at an address under its own: the rest is the function's to read.
pub async fn deeper(
    state: State<Arc<App>>,
    ctx: Open,
    Path((name, _)): Path<(String, String)>,
    request: Request,
) -> Result<Response> {
    call(state, ctx, name, request).await
}
/// Runs a function and answers with what it answered, or puts the run in the queue.
async fn call(
    State(app): State<Arc<App>>,
    Open(ctx): Open,
    name: String,
    request: Request,
) -> Result<Response> {
    let functions = of(&app)?;
    let function = functions.find(&app, &name).await?;
    allow(&ctx, &function)?;
    let (parts, body) = request.into_parts();
    let later: Later = axum::extract::Query::try_from_uri(&parts.uri)
        .map(|q| q.0)
        .unwrap_or_default();
    let queued = parts.method == "POST"
        && (parts
            .headers
            .get("x-pawabase-queue")
            .is_some_and(|v| v == "1")
            || later.queue.as_deref() == Some("1"));
    let most = if queued { MOST_QUEUED } else { MOST_BODY }.min(app.settings.max_body);
    let body = axum::body::to_bytes(body, most).await.map_err(|_| {
        Error::new(
            StatusCode::PAYLOAD_TOO_LARGE,
            "too_large",
            format!(
                "A function takes at most {} MB{}.",
                most >> 20,
                if queued { " when it is put off" } else { "" }
            ),
        )
    })?;
    // as it was sent: what comes after the name is the function's own to read
    let path = parts
        .uri
        .path()
        .splitn(5, '/')
        .nth(4)
        .map(|rest| format!("/{rest}"))
        .unwrap_or_default();
    let query = parts.uri.query().map(str::to_owned);
    let headers = headers_for(&ctx, &parts.headers);

    if queued {
        return put_off(
            &app,
            &functions,
            &name,
            &ctx,
            later,
            Sent {
                path,
                query,
                headers,
                body,
            },
        )
        .await;
    }
    let (method, actor) = (parts.method.to_string(), ctx.actor().map(str::to_owned));
    let given = Given {
        method: method.clone(),
        headers,
        body,
        path: path.clone(),
        query,
        caller: ctx.caller,
        ip: ctx.ip,
        agent: ctx.agent,
        trigger: json!({"kind": "call"}),
        event: None,
        depth: ctx.depth,
        patient: false,
    };
    let answer = run(&app, &functions, &function, None, given).await?;
    functions.history.add(
        &function,
        &method,
        if path.is_empty() { "/" } else { &path },
        actor.as_deref(),
        &answer,
    );
    Ok(respond(answer))
}

/// Puts a call in the queue and answers with the run's id.
async fn put_off(
    app: &App,
    functions: &Functions,
    function: &str,
    ctx: &Ctx,
    later: Later,
    sent: Sent,
) -> Result<Response> {
    if ctx.credential == Credential::None {
        return Err(Error::unauthorized(
            "Send one of this project's API keys in the apikey header.",
        )
        .code("missing_api_key"));
    }
    functions.room(app).await?;
    // one person's key must not stand in the way of another's
    let key = later.key.map(|key| match (&ctx.caller, ctx.is_service()) {
        (_, true) => key,
        (Some(caller), _) => format!("{}:{}", caller.id, sha256(&key)),
        (None, _) => format!("anyone:{}", sha256(&key)),
    });
    let Sent {
        path,
        query,
        headers,
        body,
    } = sent;
    let headers: Vec<_> = headers
        .into_iter()
        .filter(|(name, _)| !matches!(name.as_str(), "authorization" | "cookie" | "apikey"))
        .collect();
    let request = json!({
        "method": "POST",
        "path": path,
        "query": query,
        "headers": headers,
        "body": match std::str::from_utf8(&body) {
            Ok(text) => json!({"text": text}),
            Err(_) => json!({"base64": B64.encode(&body)}),
        },
        "ip": ctx.ip
    });
    let ask = Ask {
        delay: later.delay.unwrap_or(0.0),
        retries: later.retries,
        key,
        started_by: "call",
        depth: ctx.depth,
    };
    Ok((
        StatusCode::ACCEPTED,
        Json(
            queue::put(
                app,
                function,
                json!({"request": request, "caller": ctx.caller}),
                ask,
            )
            .await?,
        ),
    )
        .into_response())
}

/// The parts of a request that are kept until its turn comes.
struct Sent {
    path: String,
    query: Option<String>,
    headers: Vec<(String, String)>,
    body: Bytes,
}
