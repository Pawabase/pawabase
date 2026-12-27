//! `/studio/api/{service}/…`: which part of this crate answers which address.
//!
//! The same table answers a single question and each question of a batch, so a page gets the same answer either way.

use std::sync::Arc;

use crate::engine::{Admin, App, Error, Result};
use axum::Json;
use axum::body::Bytes;
use axum::extract::{OriginalUri, Query, State};
use axum::http::Method;
use axum::response::{IntoResponse, Response};
use serde_json::{Value, json};

use crate::studio::answer::{Answer, nothing};
use crate::studio::client::Studio;
use crate::studio::request::{Asked, decode};
use crate::studio::routes::session::session;
use crate::studio::{
    dashboards, database, files, functions, logs, mail, people, policies, project, realtime,
    tables, webhooks,
};

/// One question by itself: reads its body, has it answered, and sends the status that came with the answer.
pub async fn call(
    State(app): State<Arc<App>>,
    ctx: Admin,
    method: Method,
    OriginalUri(uri): OriginalUri,
    Query(query): Query<Asked>,
    body: Bytes,
) -> Result<Response> {
    let body = if body.is_empty() {
        json!({})
    } else {
        serde_json::from_slice(&body)
            .map_err(|e| Error::invalid(format!("That is not JSON: {e}.")))?
    };
    let (status, body) =
        answer(&Studio { app, ctx: ctx.0 }, method.as_str(), uri.path(), &query, body)
            .await?
            .parts();
    Ok((status, Json(body)).into_response())
}

/// Finds who answers an address. `path` is as it was asked: each part is decoded here, after it was split, so a name may have a slash in it.
pub async fn answer(
    studio: &Studio,
    method: &str,
    path: &str,
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    if path == "/studio/session" {
        return Ok(session(studio).await?.into());
    }
    if let Some(rest) = path.strip_prefix("/logs/v1/") {
        return Ok(logs::read(studio, rest, query).await?.into());
    }
    let rest = path.strip_prefix("/studio/api/").ok_or_else(nothing)?;
    let decoded: Vec<String> = rest.split('/').map(decode).collect();
    let parts: Vec<&str> = decoded.iter().skip(1).map(String::as_str).collect();
    let first = parts.first().copied().unwrap_or_default();
    match decoded[0].as_str() {
        "auth" => people::answer(studio, method, &parts, query, body).await,
        "realtime" => realtime::live(studio, method, &parts, query, body).await,
        "platform" => match first {
            "resources" | "schema" => tables::answer(studio, method, &parts, query, body).await,
            "database" => database::answer(studio, method, &parts, query, body).await,
            "policies" => policies::answer(studio, method, &parts, body).await,
            "buckets" | "storage-insights" => {
                files::answer(studio, method, &parts, query, body).await
            }
            "functions" | "function-values" | "function-events" | "function-jobs" | "triggers" => {
                functions::answer(studio, method, &parts, query, body).await
            }
            "webhooks" | "webhook-deliveries" | "incoming-webhooks" | "received-webhooks" => {
                webhooks::answer(studio, method, &parts, query, body).await
            }
            "realtime-channels" => realtime::rules(studio, method, &parts, body).await,
            "mail" | "mail-templates" => mail::answer(studio, method, &parts, query, body).await,
            "schemas" | "dashboards" => dashboards::answer(studio, method, &parts, body).await,
            _ => project::answer(studio, method, &parts, query, body).await,
        },
        _ => Err(nothing()),
    }
}
