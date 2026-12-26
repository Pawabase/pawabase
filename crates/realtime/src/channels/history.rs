//! What was said on a channel, for as long as its rule keeps it.

use kernel::{App, Result};
use serde_json::Value;

use crate::{
    channels::{
        message::Message,
        rule::{Action, Rule},
    },
    connections::identity::Identity,
    state::Realtime,
    tables::{replay, visible},
};

/// Writes a message down, if its channel keeps any, and gives it its `seq`.
pub async fn keep(app: &App, rule: &Rule, message: &mut Message) -> Result<()> {
    if rule.keep <= 0 {
        return Ok(());
    }
    let client = app.db().await?;
    let sql = "INSERT INTO realtime.messages (id, channel, event, payload, \
        sender, sent_at, until) VALUES ($1, $2, $3, $4, $5, \
        $6::timestamptz, $6::timestamptz + make_interval(secs => $7)) \
        RETURNING seq";
    let row = client
        .query_one(
            &client.prepare_cached(sql).await?,
            &[
                &message.id,
                &message.channel,
                &message.event,
                &message.payload,
                &message.from,
                &message.sent_at,
                &f64::from(rule.keep_seconds),
            ],
        )
        .await?;
    message.seq = Some(row.get(0));
    Ok(())
}

/// The last ones, oldest first.
pub async fn read(app: &App, rule: &Rule, channel: &str, limit: i64) -> Result<Vec<Message>> {
    let limit = limit.clamp(1, 1_000).min(rule.keep.into());
    if limit <= 0 {
        return Ok(vec![]);
    }
    let client = app.db().await?;
    let sql = "SELECT id, event, payload, sender, sent_at, seq FROM \
        realtime.messages WHERE channel = $1 AND until > now() ORDER BY \
        seq DESC LIMIT $2";
    let mut found: Vec<Message> = client
        .query(&client.prepare_cached(sql).await?, &[&channel, &limit])
        .await?
        .iter()
        .map(|r| Message {
            kind: "message",
            id: r.get(0),
            channel: channel.into(),
            event: r.get(1),
            payload: r.get::<_, Option<Value>>(2).unwrap_or_default(),
            from: r.get(3),
            sent_at: r.get(4),
            seq: Some(r.get(5)),
        })
        .collect();
    found.reverse();
    Ok(found)
}

/// Lets go of what is past its time, and of what is more than a channel keeps.
pub async fn tidy(app: &App, busy: &[(String, i32)]) -> Result<()> {
    let client = app.db().await?;
    client
        .execute("DELETE FROM realtime.messages WHERE until < now()", &[])
        .await?;
    for (channel, keep) in busy {
        client
            .execute(
                "DELETE FROM realtime.messages WHERE channel = $1 AND seq <= \
                 (SELECT seq FROM realtime.messages WHERE channel = $1 ORDER BY \
                 seq DESC OFFSET $2 LIMIT 1)",
                &[channel, &i64::from(*keep)],
            )
            .await?;
    }
    Ok(())
}

impl Realtime {
    /// What was said on a channel, for whoever may know. For a table's channel that is its last
    /// changes.
    pub async fn history(&self, channel: &str, who: &Identity, limit: i64) -> Result<Vec<Message>> {
        self.authorize(channel, Action::History, who, &Value::Null)?;
        if let Some(table) = channel.strip_prefix(visible::TABLE_CHANNEL_PREFIX) {
            return replay::read_changes(&self.app, table, who, limit).await;
        }
        read(&self.app, &self.rules.load().of(channel), channel, limit).await
    }
}
