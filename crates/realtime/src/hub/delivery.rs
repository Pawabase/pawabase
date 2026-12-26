//! Handing a message to everyone on a channel.

use std::{borrow::Cow, sync::atomic::Ordering};

use axum::extract::ws::Utf8Bytes;
use serde::Deserialize;

use crate::{hub::registry::Hub, locks::read_lock};

/// Takes a message to everyone on a channel. One server hands it to its own; several would pass
/// it on to each other here.
#[async_trait::async_trait]
pub trait Fanout: Send + Sync {
    async fn send(&self, hub: &Hub, channel: &str, frame: Utf8Bytes);
}

/// The fanout of a single server.
pub struct LocalFanout;

#[async_trait::async_trait]
impl Fanout for LocalFanout {
    async fn send(&self, hub: &Hub, channel: &str, frame: Utf8Bytes) {
        hub.deliver(channel, &frame);
    }
}

/// Reads only the name of the event out of a frame.
#[derive(Deserialize)]
struct NamedEvent<'a> {
    #[serde(borrow, default)]
    event: Cow<'a, str>,
}

impl Hub {
    /// Puts a frame in the queue of everyone on a channel, and counts who got it.
    pub fn deliver(&self, name: &str, frame: &Utf8Bytes) {
        let (sent, on) = {
            let channels = read_lock(&self.channels);
            channels.get(name).map_or((0, 0), |channel| {
                (
                    channel.on.values().filter(|on| on.conn.send(frame)).count(),
                    channel.on.len(),
                )
            })
        };
        self.delivered.fetch_add(sent as u64, Ordering::Relaxed);
        self.dropped
            .fetch_add((on - sent) as u64, Ordering::Relaxed);
        let event = serde_json::from_str::<NamedEvent>(frame)
            .map(|n| n.event.into_owned())
            .unwrap_or_default();
        self.saw(name, &event, sent, on - sent);
    }
}
