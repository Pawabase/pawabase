//! Sendly: one call to send, and events that say what became of it.

use std::{sync::Arc, time::Duration};
use axum::{Json, body::Bytes, extract::State, http::HeaderMap};
use hmac::{Hmac, Mac};
use kernel::{App, Error, Result, post::Refusal};
use serde_json::{Value, json};
use sha2::Sha256;
use crate::{M, provider::{Parcel, Taken}};

const API: &str = "https://api.sendlyai.com";
pub struct Sendly { pub http: reqwest::Client, pub key: String }
fn explained(status: u16, code: &str) -> Option<&'static str> {
    Some(match (status, code) {
        (_, "credits_exhausted") | (402, _) => "Sendly has no credit left for this kind of message. Buy credit in the Sendly dashboard and try again.", (401, _) => "Sendly did not accept the API key. Check that it is copied in full and has not been revoked.",
        (403, _) => "This Sendly key is not allowed to do that. It needs the messages:send scope.", (429, _) => "Sendly's sending limit for this account was reached.", _ => return None,
    })
}
impl Sendly {
    pub fn mode(&self) -> &'static str { if self.key.starts_with("sk_live_") { "live" } else if self.key.starts_with("sk_test_") { "test" } else { "unknown" } }
    async fn ask(&self, request: reqwest::RequestBuilder) -> std::result::Result<(u16, Value), String> {
        let answer = request.bearer_auth(&self.key).timeout(Duration::from_secs(15)).send().await.map_err(|_| "Sendly could not be reached.".to_owned())?;
        Ok((answer.status().as_u16(), answer.json().await.unwrap_or(Value::Null)))
    }
    pub async fn send(&self, p: &Parcel, sender: &str, reply_to: Option<&str>) -> std::result::Result<Taken, Refusal> {
        // the links in our mails are left as they are written
        let mut body = json!({"channel": "email", "to": p.to, "subject": p.subject, "tracking": false, "from": sender});
        for (name, value) in [("html", &p.html), ("text", &p.text)] { if let Some(v) = value.as_ref().filter(|v| !v.is_empty()) { body[name] = json!(v); } }
        if let Some(to) = reply_to { body["replyTo"] = json!(to); }
        for (name, list) in [("cc", &p.cc), ("bcc", &p.bcc)] { if !list.is_empty() { body[name] = json!(list); } }
        if !p.attachments.is_empty() { body["attachments"] = p.attachments.iter().map(|f| json!({"filename": f.filename, "content": f.content, "contentType": f.content_type})).collect(); }
        // the same message sent twice goes out once
        let (status, said) = self.ask(self.http.post(format!("{API}/v1/messages")).header("Idempotency-Key", &p.id).json(&body)).await.map_err(|e| (e, true))?;
        if !(200..300).contains(&status) {
            let words = match &said["message"] { Value::String(s) => s.clone(), Value::Array(all) => all.iter().filter_map(Value::as_str).collect::<Vec<_>>().join("; "), _ => format!("Sendly answered {status}.") };
            return Err((explained(status, said["code"].as_str().unwrap_or_default()).map_or(words, str::to_owned), status == 429 || status >= 500));
        }
        let (accepted, skipped) = (said["accepted"].as_i64().unwrap_or(p.to.len() as i64), said["skipped"].as_i64().unwrap_or(0));
        Ok(Taken { id: said["id"].as_str().map(str::to_owned), sent: accepted > 0 || skipped == 0, said: json!({"provider": "sendly", "status": said["status"], "accepted": accepted, "skipped": skipped, "suppressed": accepted == 0 && skipped > 0, "rejected": said["rejected"]}) })
    }
    pub async fn check(&self) -> Value {
        if self.key.is_empty() { return json!({"ok": false, "error": "No Sendly key is set."}); }
        if self.mode() == "unknown" { return json!({"ok": false, "error": "A Sendly key starts with sk_live_ or sk_test_."}); }
        match self.ask(self.http.get(format!("{API}/v1/domains"))).await {
            Err(error) => json!({"ok": false, "error": error}),
            Ok((403, _)) => json!({"ok": true, "mode": self.mode(), "domains": [], "note": "This key can send but cannot list your sending domains."}),
            Ok((status, _)) if status >= 400 => json!({"ok": false, "error": explained(status, "").map_or_else(|| format!("Sendly answered {status}."), str::to_owned)}),
            Ok((_, said)) => {
                let rows = said["data"].as_array().or(said.as_array()).cloned().unwrap_or_default();
                json!({"ok": true, "mode": self.mode(), "domains": rows.iter().filter(|r| r.is_object()).map(|r| json!({"domain": r["domain"].as_str().or(r["name"].as_str()), "verified": r["verified"] == true || ["verified", "active", "ready"].contains(&r["status"].as_str().unwrap_or_default().to_lowercase().as_str())})).collect::<Vec<_>>()})
            }
        }
    }
}

/// Signed over `<time>.<body>`, and no older than five minutes.
fn signed(secret: &str, headers: &HeaderMap, body: &[u8]) -> bool {
    let word = |name: &str| headers.get(name).and_then(|v| v.to_str().ok()).unwrap_or_default();
    let (mut time, given) = (word("sendly-timestamp").to_owned(), word("sendly-signature").trim());
    let mut all = vec![given];
    if given.contains("t=") && given.contains("v1=") {
        let pairs: Vec<(&str, &str)> = given.split(',').filter_map(|p| p.trim().split_once('=')).collect();
        if let Some((_, t)) = pairs.iter().find(|(k, _)| *k == "t") { time = (*t).to_owned(); }
        all = pairs.iter().filter(|(k, _)| *k == "v1").map(|(_, v)| *v).collect();
    }
    if time.parse::<i64>().map_or(true, |t| (chrono::Utc::now().timestamp() - t).abs() > 300) { return false; }
    all.iter().filter_map(|s| hex::decode(s).ok()).any(|s| Hmac::<Sha256>::new_from_slice(secret.as_bytes()).is_ok_and(|mut mac| { mac.update(time.as_bytes()); mac.update(b"."); mac.update(body); mac.verify_slice(&s).is_ok() }))
}
pub async fn hook(State(app): State<Arc<App>>, mail: M, headers: HeaderMap, body: Bytes) -> Result<Json<Value>> {
    let secret = mail.provider.load().webhook_secret.clone().ok_or_else(|| Error::not_found("There is nothing at this address."))?;
    if !signed(&secret, &headers, &body) { return Err(Error::unauthorized("The signature is not right.")); }
    let event: Value = serde_json::from_slice(&body).map_err(|_| Error::invalid("The body is not JSON."))?;
    let (kind, data) = (event["type"].as_str().unwrap_or_default(), &event["data"]);
    let status = match kind { "message.delivered" => Some("delivered"), "message.bounced" => Some("bounced"), "message.complained" => Some("complained"), "message.failed" => Some("failed"), "message.queued" | "message.sent" | "message.opened" | "message.clicked" => None, _ => return Ok(Json(json!({"received": true, "applied": false}))) };
    let Some(theirs) = ["messageId", "message_id"].iter().find_map(|k| data[*k].as_str()).or(data["message"]["id"].as_str()).or(data["id"].as_str()) else { return Ok(Json(json!({"received": true, "applied": false}))) };
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let Some(row) = tx.query_opt("SELECT id, status, coalesce(provider_response, '{}') FROM mail.messages WHERE message_id = $1 FOR UPDATE", &[&theirs]).await? else { return Ok(Json(json!({"received": true, "applied": false}))) };
    let (id, now, mut said): (String, String, Value) = (row.get(0), row.get(1), row.get(2));
    let mut events = said["events"].as_array().cloned().unwrap_or_default();
    // each is told at least once
    if event["id"].is_string() && events.iter().any(|e| e["id"] == event["id"]) { return Ok(Json(json!({"received": true, "applied": false}))); }
    events.push(json!({"id": event["id"], "type": kind, "recipient": data["recipient"], "detail": data["detail"], "at": if data["occurredAt"].is_null() { &event["createdAt"] } else { &data["occurredAt"] }}));
    said["events"] = events.split_off(events.len().saturating_sub(30)).into();
    if let (Some(status), Some(who)) = (status, data["recipient"].as_str()) { if !said["recipients"].is_object() { said["recipients"] = json!({}); } said["recipients"][who] = status.into(); }
    // a late "delivered" does not undo a "bounced"
    let next = match status { Some("delivered") => if now == "sent" { "delivered" } else { &now }, Some(bad) if !["bounced", "complained", "failed"].contains(&now.as_str()) => bad, _ => &now };
    let error = data["detail"].as_str().filter(|_| matches!(status, Some("bounced" | "complained" | "failed"))).map(|d| d.chars().take(1000).collect::<String>());
    tx.execute("UPDATE mail.messages SET status = $2, provider_response = $3, error = coalesce($4, error), updated_at = now() WHERE id = $1", &[&id, &next, &said, &error]).await?;
    tx.commit().await?;
    Ok(Json(json!({"received": true, "applied": true, "status": next, "id": id})))
}
