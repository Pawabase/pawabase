//! `/realtime/v1/publish` and `/realtime/v1/channels/…`: publishing, who is there, and what was
//! said, over plain HTTP.

use std::time::Duration;

use axum::{
    Json,
    extract::{Path, Query, State},
    http::{HeaderMap, Uri},
};
use kernel::{Ctx, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{channels::rule::Action, connections::identity::Identity, state::RealtimeState};

/// A message to publish.
#[derive(Deserialize)]
pub struct PublishRequest {
    channel: String,
    event: Option<String>,
    #[serde(default)]
    payload: Value,
}

/// `POST /realtime/v1/publish`: publishes one message. Everyone but servers is held to the rate
/// a connection has.
pub async fn publish(
    State(realtime): RealtimeState,
    ctx: Ctx,
    headers: HeaderMap,
    uri: Uri,
    Json(body): Json<PublishRequest>,
) -> Result<Json<Value>> {
    let who = Identity::new(&realtime.app, ctx, &headers, &uri);
    if !who.service() {
        let key = who.person().unwrap_or_else(|| who.ctx.ip.clone());
        realtime.app.limits.hit(
            format!("realtime:{key}"),
            (realtime.limits.rate * 60.0) as u32,
            Duration::from_secs(60),
        )?;
    }
    let message = realtime
        .publish(&body.channel, body.event.as_deref(), body.payload, &who)
        .await?;
    Ok(Json(
        json!({"id": message.id, "channel": message.channel, "event": message.event}),
    ))
}

/// `GET /realtime/v1/channels/{channel}/presence`: who shows themselves there now.
pub async fn presence(
    State(realtime): RealtimeState,
    ctx: Ctx,
    Path(channel): Path<String>,
    headers: HeaderMap,
    uri: Uri,
) -> Result<Json<Value>> {
    realtime.authorize(
        &channel,
        Action::Presence,
        &Identity::new(&realtime.app, ctx, &headers, &uri),
        &Value::Null,
    )?;
    Ok(Json(
        json!({"channel": channel, "members": realtime.hub.present(&channel)}),
    ))
}

/// `?limit=`: how many messages, 50 without it.
#[derive(Deserialize)]
pub struct HistoryQuery {
    pub limit: Option<i64>,
}

/// `GET /realtime/v1/channels/{channel}/history`: what was said, oldest first.
pub async fn history(
    State(realtime): RealtimeState,
    ctx: Ctx,
    Path(channel): Path<String>,
    Query(query): Query<HistoryQuery>,
    headers: HeaderMap,
    uri: Uri,
) -> Result<Json<Value>> {
    let messages = realtime
        .history(
            &channel,
            &Identity::new(&realtime.app, ctx, &headers, &uri),
            query.limit.unwrap_or(50),
        )
        .await?;
    Ok(Json(json!({"channel": channel, "messages": messages})))
}
