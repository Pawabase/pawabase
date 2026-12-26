//! What each frame of a client does. Every frame with a `ref` is answered with an `ack` of the same `ref`; a refusal always is.

use std::sync::Arc;
use kernel::{Error, Result};
use serde::Deserialize;
use serde_json::{Map, Value, json};
use crate::{Realtime, changes, conn::{Close, Conn, code}, history, limits::Bucket, live::{Asked, Live}, rules::{Action, allowed}, too_large};

#[derive(Default, Deserialize)]
#[serde(default)]
struct Frame {
    #[serde(rename = "type")] kind: String, r#ref: Value, channel: String, event: Option<String>, payload: Value, presence: Value, since: Option<i64>, meta: Map<String, Value>,
    limit: Option<i64>, token: Option<String>, id: String, resource: String, query: Map<String, Value>,
}

pub struct Session { pub rt: Arc<Realtime>, pub conn: Arc<Conn>, bucket: Bucket }
impl Session {
    pub fn new(rt: Arc<Realtime>, conn: Arc<Conn>) -> Self { Self { bucket: Bucket::new(&rt.limits), rt, conn } }

    pub async fn receive(&mut self, text: &str) -> Result<(), Close> {
        if text.len() > self.rt.limits.message_bytes { self.conn.say(json!({"type": "error", "error": "message_too_large"})); return self.pace(&Value::Null).map(|_| ()); }
        let frame: Frame = match serde_json::from_str(text) { Ok(frame) => frame, Err(error) => {
            self.conn.say(json!({"type": "error", "error": if error.is_data() { "invalid_message" } else { "invalid_json" }}));
            return self.pace(&Value::Null).map(|_| ());
        } };
        let to = match &frame.r#ref { Value::String(s) if s.len() <= 64 => frame.r#ref.clone(), Value::Number(_) => frame.r#ref.clone(), _ => Value::Null };
        if !self.pace(&to)? { return Ok(()); }
        match self.answer(frame, &to).await {
            Ok(Some(mut more)) => if !to.is_null() { more.insert("type".into(), json!("ack")); more.insert("ref".into(), to); more.insert("ok".into(), json!(true)); self.conn.say(Value::Object(more)); },
            Ok(None) => {}
            Err(error) => { if error.status == 403 { self.rt.hub.refused.fetch_add(1, std::sync::atomic::Ordering::Relaxed); } self.refuse(&to, error.code, &error.message); }
        }
        Ok(())
    }
    fn refuse(&self, to: &Value, error: &str, reason: &str) { self.conn.say(json!({"type": "ack", "ref": to, "ok": false, "error": error, "reason": reason})); }
    fn pace(&mut self, to: &Value) -> Result<bool, Close> {
        if self.bucket.take(&self.rt.limits) { return Ok(true); }
        self.refuse(to, "rate_limited", "You are sending too fast.");
        if self.bucket.out(&self.rt.limits) { return Err(Close(code::TOO_FAST, "sending too fast".into())); }
        Ok(false)
    }

    /// What goes into the ack; nothing when the answer was sent already.
    async fn answer(&self, frame: Frame, to: &Value) -> Result<Option<Map<String, Value>>> {
        let (rt, conn) = (&self.rt, &self.conn);
        let ack = |value: Value| Ok(Some(match value { Value::Object(map) => map, _ => Map::new() }));
        let channel = frame.channel.as_str();
        match frame.kind.as_str() {
            "ping" => { conn.say(json!({"type": "pong"})); Ok(None) }
            "auth" => {
                rt.become_other(conn, frame.token.as_deref())?;
                conn.say(json!({"type": "ack", "ref": to, "ok": true, "user_id": conn.who().user_id()}));
                rt.check_channels(conn);
                Live::ask_again(rt, conn).await;
                Ok(None)
            }
            "subscribe" => {
                let who = conn.who();
                rt.authorize(channel, Action::Subscribe, &who, &Value::Null)?;
                let sees = rt.sees_presence(channel, &who);
                if let Value::Object(meta) = &frame.presence { too_large(meta, rt.limits.meta_bytes, "The presence data")?; }
                let most = rt.rules.load().of(channel).most;
                if most > 0 && !who.service() && !conn.is_on(channel) && rt.hub.on(channel) >= most as usize { return Err(Error::forbidden("This channel is full.").code("capacity")); }
                rt.hub.join(conn, channel, sees, &rt.limits)?;
                conn.say(json!({"type": "ack", "ref": to, "ok": true, "channel": channel}));
                if sees {
                    rt.hub.tell_present(conn, channel);
                    if let Value::Object(meta) = frame.presence { rt.hub.track(conn, channel, meta, &rt.limits)?; }
                }
                // what was said while it was away: `since` is the `seq` of the last message it saw, 0 for all that is kept
                if let Some(since) = frame.since && let Ok(kept) = rt.history(channel, &who, 200).await { for message in kept.iter().filter(|m| m.seq.is_none_or(|n| n > since)) { conn.send(&message.frame()); } }
                Ok(None)
            }
            "unsubscribe" => { rt.hub.leave(conn, channel); ack(json!({"channel": channel})) }
            "publish" => { let message = rt.publish(channel, frame.event.as_deref(), frame.payload, &conn.who()).await?; ack(json!({"id": message.id})) }
            "presence" => {
                if !conn.is_on(channel) { return Err(Error::forbidden("Subscribe to the channel first.")); }
                if !rt.sees_presence(channel, &conn.who()) { return Err(Error::forbidden("Presence is not allowed on this channel.")); }
                too_large(&frame.meta, rt.limits.meta_bytes, "The presence data")?;
                rt.hub.track(conn, channel, frame.meta, &rt.limits)?;
                ack(json!({}))
            }
            "history" => {
                let messages = rt.history(channel, &conn.who(), frame.limit.unwrap_or(50)).await?;
                conn.say(json!({"type": "history", "ref": to, "channel": channel, "messages": messages}));
                Ok(None)
            }
            "query" => {
                let asked = Asked::read(&frame.resource, &frame.query)?;
                Live::open(rt, conn, &frame.id, asked, || { conn.say(json!({"type": "ack", "ref": to, "ok": true, "id": frame.id})); }).await?;
                Ok(None)
            }
            "unquery" => { Live::close(rt, conn, &frame.id); ack(json!({"id": frame.id})) }
            other => Err(Error::invalid(format!("There is no \"{}\" message.", other.chars().take(40).collect::<String>())).code("unknown_type")),
        }
    }
}

impl Realtime {
    /// Whether someone may do this on a channel, or why not.
    pub fn authorize(&self, channel: &str, action: Action, who: &crate::who::Who, input: &Value) -> Result<()> {
        crate::rules::check_channel(channel)?;
        if let Some(table) = channel.strip_prefix(changes::PREFIX) {
            return match action {
                Action::Subscribe | Action::History => changes::table(&self.app.catalog(), table, who).map(|_| ()),
                _ => Err(Error::forbidden("Only the table's changes are sent on this channel.")),
            };
        }
        if allowed(&self.app, &self.rules.load().of(channel), action, channel, who, input) { return Ok(()); }
        Err(Error::forbidden(match action { Action::Subscribe => "The channel's rule does not let you listen.", Action::Publish => "The channel's rule does not let you publish.", Action::Presence => "The channel's rule does not show you who is there.", Action::History => "The channel's rule does not show you what was said." }))
    }
    pub fn sees_presence(&self, channel: &str, who: &crate::who::Who) -> bool { self.authorize(channel, Action::Presence, who, &Value::Null).is_ok() }

    pub async fn publish(&self, channel: &str, event: Option<&str>, payload: Value, who: &crate::who::Who) -> Result<history::Message> {
        let event = event.filter(|e| !e.is_empty()).unwrap_or("message");
        crate::rules::check_event(event)?;
        too_large(&payload, self.limits.payload_bytes, "The payload")?;
        if self.rules.load().quiet() && !who.service() && !matches!(who.ctx.credential, kernel::Credential::Function { .. }) { return Err(Error::forbidden("Only the project's servers and functions publish.").code("publish_not_allowed")); }
        self.authorize(channel, Action::Publish, who, &payload)?;
        let rule = self.rules.load().of(channel);
        if !who.service() {
            if rule.max_bytes > 0 { too_large(&payload, rule.max_bytes as usize, "A message on this channel")?; }
            if rule.rate > 0 { self.app.limits.hit(format!("channel:{}:{}", rule.pattern, who.person().unwrap_or_else(|| who.ctx.ip.clone())), rule.rate as u32, std::time::Duration::from_secs(1))?; }
        }
        let from = if who.service() { Some("server".to_owned()) } else { who.user_id().map(str::to_owned) };
        let mut message = history::Message::new(channel, event, payload, from);
        history::keep(&self.app, &rule, &mut message).await?;
        if rule.keep > 0 { let mut kept = crate::held(&self.kept); if kept.len() < 10_000 { kept.insert(channel.to_owned(), rule.keep); } }
        self.hub.messages.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        self.fanout.send(&self.hub, channel, message.frame()).await;
        Ok(message)
    }
    pub async fn history(&self, channel: &str, who: &crate::who::Who, limit: i64) -> Result<Vec<history::Message>> {
        self.authorize(channel, Action::History, who, &Value::Null)?;
        if let Some(table) = channel.strip_prefix(changes::PREFIX) { return changes::history(&self.app, table, who, limit).await; }
        history::read(&self.app, &self.rules.load().of(channel), channel, limit).await
    }

    /// Another token on an open connection. When it is refused, the connection stays who it was.
    fn become_other(&self, conn: &Conn, token: Option<&str>) -> Result<()> {
        let who = conn.who().with(&self.app, token.filter(|t| !t.is_empty())).map_err(|error| error.code("invalid_token"))?;
        let person = who.person();
        if person != conn.who().person() {
            if let Some(person) = person.clone() && self.hub.count(conn, person, self.limits.per_person).is_err() { return Err(Error::unavailable("Too many connections for this account.").code("capacity")); }
            self.hub.uncount(conn, |word| word.starts_with("person:") && Some(word) != person.as_deref());
        }
        conn.set_who(who);
        Ok(())
    }
    /// Takes a connection off the channels it may not be on any more, and says so.
    pub fn check_channels(&self, conn: &Conn) {
        let who = conn.who();
        let on = crate::held(&conn.channels).clone();
        for channel in on {
            match self.authorize(&channel, Action::Subscribe, &who, &Value::Null) {
                Ok(()) => self.hub.set_presence(conn, &channel, self.sees_presence(&channel, &who)),
                Err(error) => { self.hub.leave(conn, &channel); conn.say(json!({"type": "channel_closed", "channel": channel, "reason": error.message})); }
            }
        }
    }
}
