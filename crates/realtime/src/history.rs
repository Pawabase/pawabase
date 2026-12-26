//! What was said on a channel, for as long as its rule keeps it.

use axum::extract::ws::Utf8Bytes;
use chrono::{DateTime, Utc};
use kernel::{App, Result};
use serde::Serialize;
use serde_json::Value;
use crate::rules::Rule;

#[derive(Clone, Debug, Serialize)]
pub struct Message {
    #[serde(rename = "type")] pub kind: &'static str, pub id: String, pub channel: String, pub event: String, pub payload: Value, pub from: Option<String>, pub sent_at: DateTime<Utc>,
    #[serde(skip_serializing_if = "Option::is_none")] pub seq: Option<i64>,
}
impl Message {
    pub fn new(channel: &str, event: &str, payload: Value, from: Option<String>) -> Self { Self { kind: "message", id: kernel::id(), channel: channel.into(), event: event.into(), payload, from, sent_at: Utc::now(), seq: None } }
    pub fn frame(&self) -> Utf8Bytes { serde_json::to_string(self).unwrap_or_default().into() }
}
pub async fn keep(app: &App, rule: &Rule, message: &mut Message) -> Result<()> {
    if rule.keep <= 0 { return Ok(()); }
    let client = app.db().await?;
    let sql = "INSERT INTO realtime.messages (id, channel, event, payload, sender, sent_at, until) VALUES ($1, $2, $3, $4, $5, $6::timestamptz, $6::timestamptz + make_interval(secs => $7)) RETURNING seq";
    let row = client.query_one(&client.prepare_cached(sql).await?, &[&message.id, &message.channel, &message.event, &message.payload, &message.from, &message.sent_at, &f64::from(rule.keep_seconds)]).await?;
    message.seq = Some(row.get(0));
    Ok(())
}
/// The last ones, oldest first.
pub async fn read(app: &App, rule: &Rule, channel: &str, limit: i64) -> Result<Vec<Message>> {
    let limit = limit.clamp(1, 1_000).min(rule.keep.into());
    if limit <= 0 { return Ok(vec![]); }
    let client = app.db().await?;
    let sql = "SELECT id, event, payload, sender, sent_at, seq FROM realtime.messages WHERE channel = $1 AND until > now() ORDER BY seq DESC LIMIT $2";
    let mut found: Vec<Message> = client.query(&client.prepare_cached(sql).await?, &[&channel, &limit]).await?.iter()
        .map(|r| Message { kind: "message", id: r.get(0), channel: channel.into(), event: r.get(1), payload: r.get::<_, Option<Value>>(2).unwrap_or_default(), from: r.get(3), sent_at: r.get(4), seq: Some(r.get(5)) }).collect();
    found.reverse();
    Ok(found)
}
/// Lets go of what is past its time, and of what is more than a channel keeps.
pub async fn tidy(app: &App, busy: &[(String, i32)]) -> Result<()> {
    let client = app.db().await?;
    client.execute("DELETE FROM realtime.messages WHERE until < now()", &[]).await?;
    for (channel, keep) in busy {
        client.execute("DELETE FROM realtime.messages WHERE channel = $1 AND seq <= (SELECT seq FROM realtime.messages WHERE channel = $1 ORDER BY seq DESC OFFSET $2 LIMIT 1)", &[channel, &i64::from(*keep)]).await?;
    }
    Ok(())
}
