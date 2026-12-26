//! Putting connections on channels, and taking them off.

use std::sync::Arc;

use kernel::{Error, Result};

use crate::{
    connections::connection::Connection,
    hub::{
        presence::presence_diff,
        registry::{Hub, Listener},
    },
    limits::Limits,
    locks::{held, write_lock},
};

impl Hub {
    /// Puts a connection on a channel. Being on it already is fine: only what it may see of
    /// presence is set again.
    pub fn join(
        &self,
        conn: &Arc<Connection>,
        name: &str,
        sees_presence: bool,
        limits: &Limits,
    ) -> Result<()> {
        let mut on = held(&conn.channels);
        if !on.iter().any(|c| c == name) {
            if on.len() >= limits.channels {
                return Err(Error::forbidden(format!(
                    "One connection can be on {} channels at most.",
                    limits.channels
                ))
                .code("capacity"));
            }
            on.push(name.to_owned());
        }
        drop(on);
        write_lock(&self.channels)
            .entry(name.to_owned())
            .or_default()
            .on
            .insert(
                conn.id.clone(),
                Listener {
                    conn: conn.clone(),
                    sees_presence,
                },
            );
        // it closed meanwhile, and `drop` may have been here already
        if conn.closed.is_cancelled() {
            self.leave(conn, name);
        }
        Ok(())
    }

    /// Takes a connection off a channel. The others are told, if it was present.
    pub fn leave(&self, conn: &Connection, name: &str) {
        held(&conn.channels).retain(|c| c != name);
        let mut channels = write_lock(&self.channels);
        let Some(channel) = channels.get_mut(name) else {
            return;
        };
        channel.on.remove(&conn.id);
        if let Some(gone) = channel.present.remove(&conn.id) {
            channel.tell_presence(&presence_diff(name, &[], &[&gone]));
        }
        if channel.on.is_empty() {
            channels.remove(name);
        }
    }
}
