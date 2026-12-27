//! Publishing: every check, then keeping it, then handing it to whoever listens.

use std::{sync::atomic::Ordering, time::Duration};

use crate::engine::{Credential, Error, Result, allowance::Meter};
use serde_json::Value;

use crate::realtime::{
    channels::{history, message::Message, names::check_event, rule::Action},
    connections::identity::Identity,
    locks::held,
    state::{Realtime, too_large},
};

impl Realtime {
    /// Publishes a message as `who`. It is kept before it is told, so whoever hears of it can
    /// also read it later.
    pub async fn publish(
        &self,
        channel: &str,
        event: Option<&str>,
        payload: Value,
        who: &Identity,
    ) -> Result<Message> {
        let event = event.filter(|e| !e.is_empty()).unwrap_or("message");
        check_event(event)?;
        too_large(&payload, self.limits.payload_bytes, "The payload")?;
        if self.rules.load().quiet()
            && !who.service()
            && !matches!(who.ctx.credential, Credential::Function { .. })
        {
            return Err(Error::forbidden("Only the project's servers and functions publish.")
                .code("publish_not_allowed"));
        }
        self.authorize(channel, Action::Publish, who, &payload)?;
        let rule = self.rules.load().of(channel);
        if !who.service() {
            if rule.max_bytes > 0 {
                too_large(&payload, rule.max_bytes as usize, "A message on this channel")?;
            }
            if rule.rate > 0 {
                self.app.limits.hit(
                    &format!(
                        "channel:{}:{}",
                        rule.pattern,
                        who.person().unwrap_or_else(|| who.ctx.ip.clone())
                    ),
                    rule.rate as u32,
                    Duration::from_secs(1),
                )?;
            }
        }
        let from = if who.service() {
            Some("server".to_owned())
        } else {
            who.user_id().map(str::to_owned)
        };
        self.app.allowance.room(Meter::Messages, 1)?;
        let mut message = Message::new(channel, event, payload, from);
        history::keep(&self.app, &rule, &mut message).await?;
        if rule.keep > 0 {
            let mut kept = held(&self.kept);
            if kept.len() < 10_000 {
                kept.insert(channel.to_owned(), rule.keep);
            }
        }
        self.hub.messages.fetch_add(1, Ordering::Relaxed);
        self.app.allowance.add(Meter::Messages, 1);
        self.fanout.send(&self.hub, channel, message.frame()).await;
        Ok(message)
    }
}
