//! Who shows themselves on a channel, and telling the others when that changes.

use axum::extract::ws::Utf8Bytes;
use chrono::Utc;
use kernel::{Error, Result};
use serde::Serialize;
use serde_json::{Map, Value, json};

use crate::{
    connections::connection::Connection,
    hub::registry::{ChannelState, Hub},
    limits::Limits,
    locks::{read_lock, write_lock},
};

/// Someone who shows themselves on a channel.
#[derive(Clone, Debug, Serialize)]
pub struct Member {
    pub presence_ref: String,
    pub connection_id: String,
    pub user_id: Option<String>,
    pub meta: Map<String, Value>,
    pub online_at: String,
}

/// The frame that says who came and who went.
pub(crate) fn presence_diff(name: &str, joins: &[&Member], leaves: &[&Member]) -> Utf8Bytes {
    json!({"type": "presence_diff", "channel": name, "joins": joins, "leaves": leaves})
        .to_string()
        .into()
}

impl ChannelState {
    /// Tells it to those who may see presence.
    pub(crate) fn tell_presence(&self, frame: &Utf8Bytes) {
        for on in self.on.values().filter(|on| on.sees_presence) {
            on.conn.send(frame);
        }
    }
}

impl Hub {
    /// Tells a connection who is there now.
    pub fn tell_present(&self, conn: &Connection, name: &str) {
        let channels = read_lock(&self.channels);
        let members: Vec<&Member> = channels
            .get(name)
            .map(|c| c.present.values().collect())
            .unwrap_or_default();
        conn.say(json!({"type": "presence_state", "channel": name, "members": members}));
    }

    /// Shows someone on a channel, or changes what is shown of them.
    pub fn track(
        &self,
        conn: &Connection,
        name: &str,
        meta: Map<String, Value>,
        limits: &Limits,
    ) -> Result<()> {
        let mut channels = write_lock(&self.channels);
        let Some(channel) = channels
            .get_mut(name)
            .filter(|c| c.on.contains_key(&conn.id))
        else {
            return Err(Error::forbidden("Subscribe to the channel first."));
        };
        let before = channel.present.get(&conn.id);
        if before.is_none() && channel.present.len() >= limits.present {
            return Err(Error::forbidden("This channel shows no more people.").code("capacity"));
        }
        let member = Member {
            presence_ref: conn.id.clone(),
            connection_id: conn.id.clone(),
            user_id: conn.who().user_id().map(str::to_owned),
            meta,
            online_at: before.map_or_else(|| Utc::now().to_rfc3339(), |m| m.online_at.clone()),
        };
        let frame = presence_diff(name, &[&member], &[]);
        channel.present.insert(conn.id.clone(), member);
        channel.tell_presence(&frame);
        Ok(())
    }

    /// The channel's rule changed what this connection may see of presence.
    pub fn set_presence(&self, conn: &Connection, name: &str, sees: bool) {
        let mut channels = write_lock(&self.channels);
        let Some(channel) = channels.get_mut(name) else {
            return;
        };
        if let Some(on) = channel.on.get_mut(&conn.id) {
            on.sees_presence = sees;
        }
        if !sees && let Some(gone) = channel.present.remove(&conn.id) {
            channel.tell_presence(&presence_diff(name, &[], &[&gone]));
        }
    }

    /// Who is present on a channel.
    pub fn present(&self, name: &str) -> Vec<Member> {
        read_lock(&self.channels)
            .get(name)
            .map(|c| c.present.values().cloned().collect())
            .unwrap_or_default()
    }
}
