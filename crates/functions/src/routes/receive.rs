//! `POST /webhooks/v1/{name}`: a message from another service.
//!
//! It is checked, written down, then answered: what the function does with it is never the
//! sender's to wait for.

use std::sync::Arc;

use axum::Json;
use axum::body::to_bytes;
use axum::extract::{Path, Request, State};
use axum::http::header::RETRY_AFTER;
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use chrono::Utc;
use kernel::{App, Error, Open, Result};
use serde_json::{Value, json};

use crate::history::clean;
use crate::state::of;
use crate::store::sources::read_kind;
use crate::webhooks::receiving::{refuse, start_function};
use crate::webhooks::verify::Options;
use crate::webhooks::verify::{Kind, check_message};
use crate::wire;

/// The largest message that is taken.
const LARGEST: usize = 1 << 20;

/// Takes a message: checks its signature, writes it down once, and queues the function it is for.
pub async fn receive(
    State(app): State<Arc<App>>,
    Open(ctx): Open,
    Path(name): Path<String>,
    request: Request,
) -> Result<Response> {
    let functions = of(&app)?;
    let (parts, body) = request.into_parts();
    let row = {
        let client = app.db().await?;
        client
            .query_opt(
                &client
                    .prepare_cached(
                        "SELECT kind, sealed, function, enabled, options FROM \
             fn.sources WHERE name = $1",
                    )
                    .await?,
                &[&name],
            )
            .await?
            .ok_or_else(|| Error::not_found("Nothing is received at this address."))?
    };
    let (kind, function): (Kind, Option<String>) = (read_kind(row.get(0))?, row.get(2));
    if !row.get::<_, bool>(3) {
        return Ok(later("This webhook is turned off for now.", 3600));
    }
    let options: Options = serde_json::from_value(row.get(4)).unwrap_or_default();
    let secret = match row.get::<_, Option<Vec<u8>>>(1) {
        Some(sealed) => {
            String::from_utf8(app.seal.open("incoming webhook", &sealed)?).unwrap_or_default()
        }
        None => String::new(),
    };
    let body = to_bytes(body, LARGEST).await.map_err(|_| {
        Error::new(
            StatusCode::PAYLOAD_TOO_LARGE,
            "too_large",
            "A webhook takes at most 1 MB.",
        )
    })?;
    let message = match check_message(
        kind,
        &options,
        &secret,
        &parts.headers,
        &body,
        Utc::now().timestamp(),
    ) {
        Ok(message) => message,
        Err(why) => {
            refuse(&app, &functions, &name, &why, &ctx.ip).await?;
            return Err(
                Error::unauthorized("The signature of this message was not accepted.")
                    .code("refused"),
            );
        }
    };
    if let Some(answer) = message.answer {
        return Ok(Json(answer).into_response());
    }
    if function.is_some() && functions.room(&app).await.is_err() {
        return Ok(later("Too much is waiting. Send it again later.", 60));
    }
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let (id, kind): (String, String) = (
        kernel::id(),
        message.kind.replace('\0', "").chars().take(200).collect(),
    );
    let key = message.id.map(|key| {
        if key.len() > 200 {
            kernel::crypto::sha256(&key)
        } else {
            key.replace('\0', "")
        }
    });
    let made = tx
        .execute(
            "INSERT INTO fn.received (id, source, key, type, ip, \
             headers, body) VALUES ($1, $2, $3, $4, $5, $6, $7) ON CONFLICT (source, key) \
             WHERE key IS NOT NULL DO NOTHING",
            &[
                &id,
                &name,
                &key,
                &kind,
                &ctx.ip,
                &clean(headers_kept(&parts.headers)),
                &&body[..],
            ],
        )
        .await?;
    if made == 0 {
        // it was here before: the sender hears it was taken, and nothing is done again
        tx.execute(
            "UPDATE fn.received SET repeats = repeats + 1 WHERE source = $1 AND key = $2",
            &[&name, &key],
        )
        .await?;
    } else if let Some(function) = &function {
        start_function(&tx, &id, &name, function).await?;
    }
    tx.commit().await?;
    app.jobs.wake();
    Ok(Json(json!({"received": true})).into_response())
}

/// Most senders keep a message that was not taken and send it again, so nothing is lost.
fn later(message: &str, seconds: u64) -> Response {
    let mut response = Error::unavailable(message).into_response();
    response.headers_mut().insert(RETRY_AFTER, seconds.into());
    response
}

/// The sender's headers that are written down: not what opens something.
fn headers_kept(headers: &HeaderMap) -> Value {
    let hidden = |name: &str| {
        wire::is_hop(name)
            || matches!(
                name,
                "host" | "cookie" | "apikey" | "authorization" | "forwarded" | "x-real-ip"
            )
            || name.starts_with("x-forwarded-")
    };
    Value::Object(
        headers
            .iter()
            .filter(|(name, _)| !hidden(name.as_str()))
            .filter_map(|(name, value)| Some((name.to_string(), value.to_str().ok()?.into())))
            .collect(),
    )
}
