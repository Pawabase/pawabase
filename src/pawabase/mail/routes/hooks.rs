//! What Sendly tells us after a message left: delivered, bounced, complained.
//!
//! The address is open to the internet, so an event counts only when its signature is right.

use crate::engine::Json;
use ax1s_http::{HeaderMap, post};
use bytes::Bytes;
use std::sync::Arc;

use crate::engine::{App, Error, Result};
use hmac::{Hmac, Mac};
use serde_json::{Value, json};
use sha2::Sha256;

use crate::mail::state::Mail;

/// Whether an event was signed with our secret.
///
/// The signature covers `<time>.<body>`, and the time may be five minutes off at most, so a copied
/// event cannot be replayed later. During a change of secrets several signatures may be sent; one
/// that fits is enough.
fn signed(secret: &str, headers: &HeaderMap, body: &[u8]) -> bool {
    let word = |name: &str| headers.get(name).and_then(|v| v.to_str().ok()).unwrap_or_default();
    let (mut time, given) = (word("sendly-timestamp").to_owned(), word("sendly-signature").trim());
    let mut all = vec![given];
    if given.contains("t=") && given.contains("v1=") {
        let pairs: Vec<(&str, &str)> =
            given.split(',').filter_map(|p| p.trim().split_once('=')).collect();
        if let Some((_, t)) = pairs.iter().find(|(k, _)| *k == "t") {
            time = (*t).to_owned();
        }
        all = pairs.iter().filter(|(k, _)| *k == "v1").map(|(_, v)| *v).collect();
    }
    if time.parse::<i64>().map_or(true, |t| (chrono::Utc::now().timestamp() - t).abs() > 300) {
        return false;
    }
    all.iter().filter_map(|s| hex::decode(s).ok()).any(|s| {
        Hmac::<Sha256>::new_from_slice(secret.as_bytes()).is_ok_and(|mut mac| {
            mac.update(time.as_bytes());
            mac.update(b".");
            mac.update(body);
            mac.verify_slice(&s).is_ok()
        })
    })
}

/// `POST /mail/v1/hooks/sendly`: updates the message an event is about.
///
/// Events may arrive twice and out of order. One seen before is ignored, and a late "delivered"
/// does not undo a "bounced". An event about a message we do not know is accepted, or Sendly would
/// send it again for days.
#[post("/mail/v1/hooks/sendly")]
pub async fn hook(
    app: Arc<App>,
    mail: Arc<Mail>,
    headers: HeaderMap,
    body: Bytes,
) -> Result<Json<Value>> {
    take(&app, &mail, &headers, &body).await
}

/// The same for a project's own account at Sendly.
#[post("/mail/v1/hooks/sendly/own")]
pub async fn own_hook(
    app: Arc<App>,
    mail: Arc<Mail>,
    headers: HeaderMap,
    body: Bytes,
) -> Result<Json<Value>> {
    take(&app, &mail, &headers, &body).await
}

async fn take(app: &App, mail: &Mail, headers: &HeaderMap, body: &[u8]) -> Result<Json<Value>> {
    let secret = mail
        .provider
        .load()
        .webhook_secret
        .clone()
        .ok_or_else(|| Error::not_found("There is nothing at this address."))?;
    if !signed(&secret, &headers, &body) {
        return Err(Error::unauthorized("The signature is not right."));
    }
    let event: Value =
        serde_json::from_slice(&body).map_err(|_| Error::invalid("The body is not JSON."))?;
    let (kind, data) = (event["type"].as_str().unwrap_or_default(), &event["data"]);
    let status = match kind {
        "message.delivered" => Some("delivered"),
        "message.bounced" => Some("bounced"),
        "message.complained" => Some("complained"),
        "message.failed" => Some("failed"),
        "message.queued" | "message.sent" | "message.opened" | "message.clicked" => None,
        _ => return Ok(Json(json!({"received": true, "applied": false}))),
    };
    let Some(theirs) = ["messageId", "message_id"]
        .iter()
        .find_map(|k| data[*k].as_str())
        .or(data["message"]["id"].as_str())
        .or(data["id"].as_str())
    else {
        return Ok(Json(json!({"received": true, "applied": false})));
    };
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let Some(row) = tx
        .query_opt(
            "SELECT id, status, coalesce(provider_response, '{}') \
                FROM mail.messages WHERE message_id = $1 FOR UPDATE",
            &[&theirs],
        )
        .await?
    else {
        return Ok(Json(json!({"received": true, "applied": false})));
    };
    let (id, now, mut said): (String, String, Value) = (row.get(0), row.get(1), row.get(2));
    let mut events = said["events"].as_array().cloned().unwrap_or_default();
    // each is told at least once
    if event["id"].is_string() && events.iter().any(|e| e["id"] == event["id"]) {
        return Ok(Json(json!({"received": true, "applied": false})));
    }
    events.push(json!({
        "id": event["id"],
        "type": kind,
        "recipient": data["recipient"],
        "detail": data["detail"],
        "at": if data["occurredAt"].is_null() {
            &event["createdAt"]
        } else {
            &data["occurredAt"]
        },
    }));
    said["events"] = events.split_off(events.len().saturating_sub(30)).into();
    if let (Some(status), Some(who)) = (status, data["recipient"].as_str()) {
        if !said["recipients"].is_object() {
            said["recipients"] = json!({});
        }
        said["recipients"][who] = status.into();
    }
    // a late "delivered" does not undo a "bounced"
    let next = match status {
        Some("delivered") => {
            if now == "sent" {
                "delivered"
            } else {
                &now
            }
        }
        Some(bad) if !["bounced", "complained", "failed"].contains(&now.as_str()) => bad,
        _ => &now,
    };
    let error = data["detail"]
        .as_str()
        .filter(|_| matches!(status, Some("bounced" | "complained" | "failed")))
        .map(|d| d.chars().take(1000).collect::<String>());
    tx.execute(
        "UPDATE mail.messages SET status = $2, provider_response = $3, \
            error = coalesce($4, error), updated_at = now() \
            WHERE id = $1",
        &[&id, &next, &said, &error],
    )
    .await?;
    tx.commit().await?;
    Ok(Json(json!({"received": true, "applied": true, "status": next, "id": id})))
}
