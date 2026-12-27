//! `/realtime/v1/manage/connections`: who is connected right now, and sending one of them away.

use std::sync::Arc;

use crate::engine::Json;
use ax1s_http::{Status, delete, get};
use std::sync::atomic::Ordering;

use crate::engine::{Admin, Error, Result};
use serde_json::{Value, json};

use crate::realtime::{connections::connection::Connection, locks::held, state::Realtime};

/// A connection as Studio shows it.
pub(crate) fn describe_connection(conn: &Connection) -> Value {
    let who = conn.who();
    let role = if who.service() {
        "service"
    } else if who.user_id().is_some() {
        "authenticated"
    } else {
        "anon"
    };
    json!({
        "id": conn.id,
        "user_id": who.user_id(),
        "role": role,
        "ip": who.ctx.ip,
        "user_agent": who.ctx.agent,
        "connected_at": conn.since,
        "channels": *held(&conn.channels),
        "pending": conn.pending(),
        "received": conn.sent.load(Ordering::Relaxed),
        "token_expires_in": who.until.map(|u| u - chrono::Utc::now().timestamp()),
    })
}

/// `GET …/connections`: the newest 1000 first, and how many there are.
#[get("/realtime/v1/manage/connections")]
pub async fn connections(realtime: Arc<Realtime>, _: Admin) -> Json<Value> {
    let mut all = realtime.hub.all();
    all.sort_by(|a, b| b.id.cmp(&a.id));
    Json(json!({
        "data": all.iter().take(1000).map(|c| describe_connection(c)).collect::<Vec<_>>(),
        "total": all.len(),
    }))
}

/// `DELETE …/connections/{id}`: closes one. The client may connect again: this takes no access
/// away.
#[delete("/realtime/v1/manage/connections/{id}")]
pub async fn disconnect(realtime: Arc<Realtime>, _: Admin, id: String) -> Result<Status> {
    let conn = realtime
        .hub
        .all()
        .into_iter()
        .find(|c| c.id == id)
        .ok_or_else(|| Error::not_found("It is not connected any more."))?;
    conn.close(1000, "closed in Studio");
    Ok(Status::NO_CONTENT)
}
