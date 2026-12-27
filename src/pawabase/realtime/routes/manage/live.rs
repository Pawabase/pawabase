//! `/realtime/v1/manage/live` and `/activity`: the channels in use, who is on them and what was
//! told last.

use std::sync::Arc;

use crate::engine::Json;
use crate::engine::{Admin, Error, Result};
use ax1s_http::{HeaderMap, Path, Query, Status, Uri, delete, get, routes};
use serde_json::{Value, json};

use crate::realtime::{
    connections::{connection::Connection, identity::Identity},
    routes::{channels::HistoryQuery, manage::connections::describe_connection},
    state::Realtime,
    tables::visible,
};

/// `GET …/live`: every channel someone is on, or that carried something since the start.
#[get("/realtime/v1/manage/live")]
pub async fn channels(realtime: Arc<Realtime>, _: Admin) -> Json<Value> {
    let (mut seen, mut all) = (realtime.hub.seen(), Vec::new());
    for (name, on, present) in realtime.hub.busy() {
        let s = seen.remove(&name).unwrap_or_default();
        all.push((
            on,
            s.last_at,
            json!({
                "channel": name,
                "subscribers": on,
                "presence": present,
                "published": s.published,
                "delivered": s.delivered,
                "last_at": (s.last_at > 0).then_some(s.last_at),
            }),
        ));
    }
    for (name, s) in seen {
        all.push((
            0,
            s.last_at,
            json!({
                "channel": name,
                "subscribers": 0,
                "presence": 0,
                "published": s.published,
                "delivered": s.delivered,
                "last_at": s.last_at,
            }),
        ));
    }
    all.sort_by(|a, b| (b.0, b.1).cmp(&(a.0, a.1)));
    all.truncate(1000);
    Json(json!({"data": all.into_iter().map(|a| a.2).collect::<Vec<_>>()}))
}

/// `GET …/live/{channel}`: one channel with its listeners, its last messages, and the rule that
/// holds for it.
#[get("/realtime/v1/manage/live/{channel}")]
pub async fn channel(
    realtime: Arc<Realtime>,
    admin: Admin,
    headers: HeaderMap,
    uri: Uri,
    Path(name): Path<String>,
    Query(asked): Query<HistoryQuery>,
) -> Result<Json<Value>> {
    let who = Identity::new(&realtime.app, admin.0.clone(), &headers, &uri);
    let rules = realtime.rules.load();
    let (rule, configured) = (rules.of(&name), rules.configured(&name).is_some());
    let mut rule = json!({
        "pattern": rule.pattern,
        "subscribe": rule.subscribe,
        "publish": rule.publish,
        "presence": rule.presence,
        "history": rule.history,
        "keep": rule.keep,
        "keep_seconds": rule.keep_seconds,
        "description": rule.description,
        "most": rule.most,
        "rate": rule.rate,
        "max_bytes": rule.max_bytes,
        "configured": configured,
    });
    if name.starts_with(visible::TABLE_CHANNEL_PREFIX) {
        rule["pattern"] = name.as_str().into();
        rule["configured"] = true.into();
    }
    let history =
        realtime.history(&name, &who, asked.limit.unwrap_or(50)).await.unwrap_or_default();
    Ok(Json(json!({
        "channel": name,
        "subscribers": realtime.hub.listeners(&name).iter().map(|c| describe_connection(c)).collect::<Vec<_>>(),
        "history": history,
        "presence": realtime.hub.present(&name),
        "stats": realtime.hub.seen().remove(&name).unwrap_or_default(),
        "rule": rule,
    })))
}

/// `DELETE …/live/{channel}/subscribers/{id}`: takes one connection off a channel.
#[delete("/realtime/v1/manage/live/{channel}/subscribers/{id}")]
pub async fn remove(
    realtime: Arc<Realtime>,
    _: Admin,
    Path((name, id)): Path<(String, String)>,
) -> Result<Status> {
    let conn = realtime
        .hub
        .listeners(&name)
        .into_iter()
        .find(|c| c.id == id)
        .ok_or_else(|| Error::not_found("It is not on this channel any more."))?;
    take_off_channel(&realtime, &conn, &name);
    Ok(Status::NO_CONTENT)
}

/// `DELETE …/live/{channel}/subscribers`: takes everyone off a channel.
#[delete("/realtime/v1/manage/live/{channel}/subscribers")]
pub async fn clear(realtime: Arc<Realtime>, _: Admin, Path(name): Path<String>) -> Status {
    for conn in realtime.hub.listeners(&name) {
        take_off_channel(&realtime, &conn, &name);
    }
    Status::NO_CONTENT
}

/// Takes a connection off a channel, and tells it so.
fn take_off_channel(realtime: &Realtime, conn: &Connection, name: &str) {
    realtime.hub.leave(conn, name);
    conn.say(json!({
        "type": "channel_closed",
        "channel": name,
        "reason": "Taken off the channel in Studio.",
    }));
}

/// `GET …/activity`: the last things that were told, the newest first.
#[get("/realtime/v1/manage/activity")]
pub async fn activity(realtime: Arc<Realtime>, _: Admin) -> Json<Value> {
    Json(json!({"deliveries": realtime.hub.recent(), "errors": []}))
}
