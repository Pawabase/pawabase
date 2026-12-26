//! Where a running function asks for things: `pawabase`, `admin`, `can`, `sql`, `cache`, `emit`,
//! `queue` (runner/src/context.js).
//!
//! Every call has a word of its own that stops working when it ends, and what that word opens is
//! decided here: the code holds no key and no password.

mod api;
mod asks;

use std::sync::Arc;

use axum::body::to_bytes;
use axum::extract::Request;
use axum::response::{IntoResponse, Response};
use axum::{Json, Router};
use kernel::{App, Error, Result};
use serde::de::DeserializeOwned;
use serde_json::json;

use crate::bridge::api::forward;
use crate::bridge::asks::{emit, is_allowed, put_off, run_sql, use_cache};
use crate::state::{Functions, of};
use crate::wire;

/// Answers the functions process, on a socket only this user of the machine can open.
pub fn serve(app: Arc<App>, functions: &Functions) -> anyhow::Result<()> {
    let listener = tokio::net::UnixListener::bind(functions.runtime.core())?;
    let router = Router::new().fallback(move |request: Request| {
        let app = app.clone();
        async move {
            answer(&app, request)
                .await
                .unwrap_or_else(IntoResponse::into_response)
        }
    });
    tokio::spawn(async move {
        if let Err(error) = axum::serve(listener, router).await {
            tracing::error!(%error, "functions cannot reach the project any more");
        }
    });
    Ok(())
}

/// Checks who asks, and sends the question to the part that answers it.
async fn answer(app: &Arc<App>, request: Request) -> Result<Response> {
    let functions = of(app)?;
    let (parts, body) = request.into_parts();
    let said = |name: &str| {
        parts
            .headers
            .get(name)
            .and_then(|v| v.to_str().ok())
            .unwrap_or_default()
    };
    if !functions.runtime.knows(said(wire::WORD)) {
        return Err(Error::forbidden("Only the functions process may ask here."));
    }
    let call = functions.call(said(wire::CALL))?;
    let path = parts.uri.path().to_owned();
    if let Some(to) = path.strip_prefix("/caller/") {
        return forward(app, &call, &parts, body, to, false).await;
    }
    if let Some(to) = path.strip_prefix("/admin/") {
        return forward(app, &call, &parts, body, to, true).await;
    }
    let body = to_bytes(body, wire::LARGEST)
        .await
        .map_err(|_| Error::invalid("That is too large."))?;
    Ok(Json(match path.as_str() {
        "/can" => is_allowed(app, &call, read(&body)?)?,
        "/sql" => run_sql(app, &call, read(&body)?).await?,
        "/cache" => json!({"value": use_cache(&functions, read(&body)?)?}),
        "/emit" => emit(app, &call, read(&body)?).await?,
        "/queue" => put_off(app, &functions, &call, read(&body)?).await?,
        _ => return Err(Error::not_found("There is nothing here.")),
    })
    .into_response())
}

/// Reads a question.
fn read<T: DeserializeOwned>(body: &[u8]) -> Result<T> {
    serde_json::from_slice(body).map_err(|e| Error::invalid(format!("That could not be read: {e}")))
}
/// The error for something the function's settings do not allow.
pub fn turned_off(what: &str) -> Error {
    Error::forbidden(format!(
        "{what} is off for this function. Turn it on in the function's settings."
    ))
    .code("not_allowed")
}
