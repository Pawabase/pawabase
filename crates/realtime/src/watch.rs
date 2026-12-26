//! Who is connected and what is said, as it is right now on this server: for Studio.

use std::sync::{Arc, atomic::Ordering};
use axum::{Json, extract::{Path, Query}, http::{HeaderMap, StatusCode, Uri}};
use kernel::{Admin, Error, Result};
use serde_json::{Value, json};
use crate::{Realtime, changes, conn::Conn, held, http::Limit, who::Who};

fn shown(conn: &Conn) -> Value {
    let who = conn.who();
    json!({"id": conn.id, "user_id": who.user_id(), "role": if who.service() { "service" } else if who.user_id().is_some() { "authenticated" } else { "anon" }, "ip": who.ctx.ip, "user_agent": who.ctx.agent, "connected_at": conn.since,
        "channels": *held(&conn.channels), "pending": conn.pending(), "received": conn.sent.load(Ordering::Relaxed), "token_expires_in": who.until.map(|u| u - chrono::Utc::now().timestamp())})
}
pub async fn connections(rt: Arc<Realtime>, _: Admin) -> Json<Value> {
    let mut all = rt.hub.all();
    all.sort_by(|a, b| b.id.cmp(&a.id));
    Json(json!({"data": all.iter().take(1000).map(|c| shown(c)).collect::<Vec<_>>(), "total": all.len()}))
}
pub async fn disconnect(rt: Arc<Realtime>, _: Admin, Path(id): Path<String>) -> Result<StatusCode> {
    let conn = rt.hub.all().into_iter().find(|c| c.id == id).ok_or_else(|| Error::not_found("It is not connected any more."))?;
    conn.close(1000, "closed in Studio");
    Ok(StatusCode::NO_CONTENT)
}
/// Every channel someone is on, or that carried something since the start.
pub async fn channels(rt: Arc<Realtime>, _: Admin) -> Json<Value> {
    let (mut seen, mut all) = (rt.hub.seen(), Vec::new());
    for (name, on, present) in rt.hub.busy() { let s = seen.remove(&name).unwrap_or_default(); all.push((on, s.last_at, json!({"channel": name, "subscribers": on, "presence": present, "published": s.published, "delivered": s.delivered, "last_at": (s.last_at > 0).then_some(s.last_at)}))); }
    for (name, s) in seen { all.push((0, s.last_at, json!({"channel": name, "subscribers": 0, "presence": 0, "published": s.published, "delivered": s.delivered, "last_at": s.last_at}))); }
    all.sort_by(|a, b| (b.0, b.1).cmp(&(a.0, a.1)));
    all.truncate(1000);
    Json(json!({"data": all.into_iter().map(|a| a.2).collect::<Vec<_>>()}))
}
pub async fn channel(rt: Arc<Realtime>, admin: Admin, headers: HeaderMap, uri: Uri, Path(name): Path<String>, Query(asked): Query<Limit>) -> Result<Json<Value>> {
    let who = Who::new(&rt.app, admin.0.clone(), &headers, &uri);
    let rules = rt.rules.load();
    let (rule, configured) = (rules.of(&name), rules.configured(&name).is_some());
    let mut rule = json!({"pattern": rule.pattern, "subscribe": rule.subscribe, "publish": rule.publish, "presence": rule.presence, "history": rule.history, "keep": rule.keep, "keep_seconds": rule.keep_seconds, "description": rule.description, "most": rule.most, "rate": rule.rate, "max_bytes": rule.max_bytes, "configured": configured});
    if name.starts_with(changes::PREFIX) { rule["pattern"] = name.as_str().into(); rule["configured"] = true.into(); }
    let history = rt.history(&name, &who, asked.limit.unwrap_or(50)).await.unwrap_or_default();
    Ok(Json(json!({"channel": name, "subscribers": rt.hub.listeners(&name).iter().map(|c| shown(c)).collect::<Vec<_>>(), "history": history, "presence": rt.hub.present(&name), "stats": rt.hub.seen().remove(&name).unwrap_or_default(), "rule": rule})))
}
pub async fn remove(rt: Arc<Realtime>, _: Admin, Path((name, id)): Path<(String, String)>) -> Result<StatusCode> {
    let conn = rt.hub.listeners(&name).into_iter().find(|c| c.id == id).ok_or_else(|| Error::not_found("It is not on this channel any more."))?;
    take_off(&rt, &conn, &name);
    Ok(StatusCode::NO_CONTENT)
}
pub async fn clear(rt: Arc<Realtime>, _: Admin, Path(name): Path<String>) -> StatusCode {
    for conn in rt.hub.listeners(&name) { take_off(&rt, &conn, &name); }
    StatusCode::NO_CONTENT
}
fn take_off(rt: &Realtime, conn: &Conn, name: &str) { rt.hub.leave(conn, name); conn.say(json!({"type": "channel_closed", "channel": name, "reason": "Taken off the channel in Studio."})); }
pub async fn activity(rt: Arc<Realtime>, _: Admin) -> Json<Value> { Json(json!({"deliveries": rt.hub.recent(), "errors": []})) }
