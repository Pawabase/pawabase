//! The same over plain HTTP: an event stream, publishing, who is there and what was said.

use std::{convert::Infallible, sync::Arc, time::Duration};
use axum::{Json, extract::{Path, Query, State}, http::{HeaderMap, Uri}, response::sse::{Event, KeepAlive, Sse}};
use futures::Stream;
use kernel::{App, Ctx, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};
use crate::{Realtime, conn::Conn, rules::Action, socket::Leaving, who::Who};

const MOST_CHANNELS: usize = 20;

#[derive(Deserialize)] pub struct Channels { #[serde(default)] channels: String }
pub async fn listen(rt: Arc<Realtime>, State(app): State<Arc<App>>, ctx: Ctx, Query(query): Query<Channels>, headers: HeaderMap, uri: Uri) -> Result<Sse<impl Stream<Item = Result<Event, Infallible>>>> {
    let channels: Vec<&str> = query.channels.split(',').map(str::trim).filter(|c| !c.is_empty()).collect();
    if channels.is_empty() { return Err(Error::invalid("Name at least one channel in ?channels=.")); }
    if channels.len() > MOST_CHANNELS { return Err(Error::invalid(format!("One stream has {MOST_CHANNELS} channels at most."))); }
    let who = Who::new(&app, ctx, &headers, &uri);
    for channel in &channels { rt.authorize(channel, Action::Subscribe, &who, &Value::Null)?; }
    let (conn, queue) = Conn::new(who, &rt.limits);
    rt.hub.admit(&conn, &rt.limits)?;
    let leaving = Leaving(rt.clone(), conn.clone());
    conn.say(json!({"type": "welcome", "connection_id": conn.id, "channels": channels}));
    for channel in &channels { rt.hub.join(&conn, channel, rt.sees_presence(channel, &conn.who()), &rt.limits)?; }
    let stream = futures::stream::unfold((queue, leaving, false), |(mut queue, leaving, over)| async move {
        if over { return None; }
        if let Some(frame) = queue.next().await { return Some((Ok(Event::default().data(frame.as_str())), (queue, leaving, false))); }
        // the last thing said is why it ended
        let why = queue.conn.why()?;
        Some((Ok(Event::default().data(json!({"type": "closed", "code": why.0, "reason": why.1}).to_string())), (queue, leaving, true)))
    });
    Ok(Sse::new(stream).keep_alive(KeepAlive::new().interval(Duration::from_secs(15))))
}

#[derive(Deserialize)] pub struct Publish { channel: String, event: Option<String>, #[serde(default)] payload: Value }
pub async fn publish(rt: Arc<Realtime>, State(app): State<Arc<App>>, ctx: Ctx, headers: HeaderMap, uri: Uri, Json(body): Json<Publish>) -> Result<Json<Value>> {
    let who = Who::new(&app, ctx, &headers, &uri);
    if !who.service() {
        let key = who.person().unwrap_or_else(|| who.ctx.ip.clone());
        app.limits.hit(format!("realtime:{key}"), (rt.limits.rate * 60.0) as u32, Duration::from_secs(60))?;
    }
    let message = rt.publish(&body.channel, body.event.as_deref(), body.payload, &who).await?;
    Ok(Json(json!({"id": message.id, "channel": message.channel, "event": message.event})))
}
pub async fn presence(rt: Arc<Realtime>, State(app): State<Arc<App>>, ctx: Ctx, Path(channel): Path<String>, headers: HeaderMap, uri: Uri) -> Result<Json<Value>> {
    rt.authorize(&channel, Action::Presence, &Who::new(&app, ctx, &headers, &uri), &Value::Null)?;
    Ok(Json(json!({"channel": channel, "members": rt.hub.present(&channel)})))
}
#[derive(Deserialize)] pub struct Limit { pub limit: Option<i64> }
pub async fn history(rt: Arc<Realtime>, State(app): State<Arc<App>>, ctx: Ctx, Path(channel): Path<String>, Query(query): Query<Limit>, headers: HeaderMap, uri: Uri) -> Result<Json<Value>> {
    let messages = rt.history(&channel, &Who::new(&app, ctx, &headers, &uri), query.limit.unwrap_or(50)).await?;
    Ok(Json(json!({"channel": channel, "messages": messages})))
}
