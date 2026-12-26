//! Whether someone may do something on a channel.
//!
//! Asked when it is done, and again for everyone who is connected when the rules, the policies
//! or the keys change.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::{
    channels::{
        names::check_channel,
        rule::{Action, rule_allows},
    },
    connections::{connection::Connection, identity::Identity},
    locks::held,
    state::Realtime,
    tables::visible,
};

impl Realtime {
    /// Whether someone may do this on a channel, or why not.
    pub fn authorize(
        &self,
        channel: &str,
        action: Action,
        who: &Identity,
        input: &Value,
    ) -> Result<()> {
        check_channel(channel)?;
        if let Some(table) = channel.strip_prefix(visible::TABLE_CHANNEL_PREFIX) {
            return match action {
                Action::Subscribe | Action::History => {
                    visible::heard_table(&self.app.catalog(), table, who).map(|_| ())
                }
                _ => Err(Error::forbidden(
                    "Only the table's changes are sent on this channel.",
                )),
            };
        }
        if rule_allows(
            &self.app,
            &self.rules.load().of(channel),
            action,
            channel,
            who,
            input,
        ) {
            return Ok(());
        }
        Err(Error::forbidden(match action {
            Action::Subscribe => "The channel's rule does not let you listen.",
            Action::Publish => "The channel's rule does not let you publish.",
            Action::Presence => "The channel's rule does not show you who is there.",
            Action::History => "The channel's rule does not show you what was said.",
        }))
    }

    /// Whether someone may see who is there.
    pub fn sees_presence(&self, channel: &str, who: &Identity) -> bool {
        self.authorize(channel, Action::Presence, who, &Value::Null)
            .is_ok()
    }

    /// Takes a connection off the channels it may not be on any more, and says so.
    pub fn check_channels(&self, conn: &Connection) {
        let who = conn.who();
        let on = held(&conn.channels).clone();
        for channel in on {
            match self.authorize(&channel, Action::Subscribe, &who, &Value::Null) {
                Ok(()) => self
                    .hub
                    .set_presence(conn, &channel, self.sees_presence(&channel, &who)),
                Err(error) => {
                    self.hub.leave(conn, &channel);
                    conn.say(json!({
                        "type": "channel_closed",
                        "channel": channel,
                        "reason": error.message,
                    }));
                }
            }
        }
    }
}
