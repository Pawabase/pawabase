//! What each kind of frame does: subscribing, publishing, presence, history, and live queries.

use kernel::{Error, Result};
use serde::Deserialize;
use serde_json::{Map, Value, json};

use crate::{
    channels::rule::Action,
    connections::session::Session,
    live::{query::LiveQuery, registry::Live},
    state::too_large,
};

/// A frame as a client sends it. Every kind uses the few fields it needs.
#[derive(Default, Deserialize)]
#[serde(default)]
pub(crate) struct ClientFrame {
    #[serde(rename = "type")]
    pub(crate) kind: String,
    pub(crate) r#ref: Value,
    pub(crate) channel: String,
    pub(crate) event: Option<String>,
    pub(crate) payload: Value,
    pub(crate) presence: Value,
    pub(crate) since: Option<i64>,
    pub(crate) meta: Map<String, Value>,
    pub(crate) limit: Option<i64>,
    pub(crate) token: Option<String>,
    pub(crate) id: String,
    pub(crate) resource: String,
    pub(crate) query: Map<String, Value>,
}

impl Session {
    /// Does what a frame asks.
    ///
    /// Returns what goes into the `ack`, or nothing when the answer was sent already.
    pub(crate) async fn answer(
        &self,
        frame: ClientFrame,
        to: &Value,
    ) -> Result<Option<Map<String, Value>>> {
        let (realtime, conn) = (&self.realtime, &self.conn);
        let ack = |value: Value| {
            Ok(Some(match value {
                Value::Object(map) => map,
                _ => Map::new(),
            }))
        };
        let channel = frame.channel.as_str();
        match frame.kind.as_str() {
            "ping" => {
                conn.say(json!({"type": "pong"}));
                Ok(None)
            }
            "auth" => {
                realtime.become_other(conn, frame.token.as_deref())?;
                conn.say(
                    json!({"type": "ack", "ref": to, "ok": true, "user_id": conn.who().user_id()}),
                );
                realtime.check_channels(conn);
                Live::ask_again(realtime, conn).await;
                Ok(None)
            }
            "subscribe" => self.subscribe(frame, to).await,
            "unsubscribe" => {
                realtime.hub.leave(conn, channel);
                ack(json!({"channel": channel}))
            }
            "publish" => {
                let message = realtime
                    .publish(channel, frame.event.as_deref(), frame.payload, &conn.who())
                    .await?;
                ack(json!({"id": message.id}))
            }
            "presence" => {
                if !conn.is_on(channel) {
                    return Err(Error::forbidden("Subscribe to the channel first."));
                }
                if !realtime.sees_presence(channel, &conn.who()) {
                    return Err(Error::forbidden("Presence is not allowed on this channel."));
                }
                too_large(&frame.meta, realtime.limits.meta_bytes, "The presence data")?;
                realtime
                    .hub
                    .track(conn, channel, frame.meta, &realtime.limits)?;
                ack(json!({}))
            }
            "history" => {
                let messages = realtime
                    .history(channel, &conn.who(), frame.limit.unwrap_or(50))
                    .await?;
                conn.say(
                    json!({"type": "history", "ref": to, "channel": channel, "messages": messages}),
                );
                Ok(None)
            }
            "query" => {
                let asked = LiveQuery::read(&frame.resource, &frame.query)?;
                Live::open(realtime, conn, &frame.id, asked, || {
                    conn.say(json!({"type": "ack", "ref": to, "ok": true, "id": frame.id}));
                })
                .await?;
                Ok(None)
            }
            "unquery" => {
                Live::close(realtime, conn, &frame.id);
                ack(json!({"id": frame.id}))
            }
            other => Err(Error::invalid(format!(
                "There is no \"{}\" message.",
                other.chars().take(40).collect::<String>()
            ))
            .code("unknown_type")),
        }
    }

    /// Puts the connection on a channel.
    ///
    /// The order of the answers matters: first the `ack`, then who is present, then what was
    /// missed.
    pub(crate) async fn subscribe(
        &self,
        frame: ClientFrame,
        to: &Value,
    ) -> Result<Option<Map<String, Value>>> {
        let (realtime, conn) = (&self.realtime, &self.conn);
        let channel = frame.channel.as_str();
        let who = conn.who();
        realtime.authorize(channel, Action::Subscribe, &who, &Value::Null)?;
        let sees = realtime.sees_presence(channel, &who);
        if let Value::Object(meta) = &frame.presence {
            too_large(meta, realtime.limits.meta_bytes, "The presence data")?;
        }
        let most = realtime.rules.load().of(channel).most;
        if most > 0
            && !who.service()
            && !conn.is_on(channel)
            && realtime.hub.on(channel) >= most as usize
        {
            return Err(Error::forbidden("This channel is full.").code("capacity"));
        }
        realtime.hub.join(conn, channel, sees, &realtime.limits)?;
        conn.say(json!({"type": "ack", "ref": to, "ok": true, "channel": channel}));
        if sees {
            realtime.hub.tell_present(conn, channel);
            if let Value::Object(meta) = frame.presence {
                realtime.hub.track(conn, channel, meta, &realtime.limits)?;
            }
        }
        // what was said while it was away: `since` is the `seq` of the last message it saw, 0
        // for all that is kept
        if let Some(since) = frame.since
            && let Ok(kept) = realtime.history(channel, &who, 200).await
        {
            for message in kept.iter().filter(|m| m.seq.is_none_or(|n| n > since)) {
                conn.send(&message.frame());
            }
        }
        Ok(None)
    }
}
