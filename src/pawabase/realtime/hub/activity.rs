//! What each channel carried, and the last things that were told: for Studio.
//!
//! Both are bounded. A project with endless channel names forgets the quiet ones.

use std::collections::HashMap;

use chrono::{DateTime, Utc};
use serde::Serialize;

use crate::realtime::{hub::registry::Hub, locks::held};

/// Channels that are counted. Past it, those quiet for an hour are forgotten.
const MOST_CHANNELS_COUNTED: usize = 5_000;

/// Deliveries that are remembered.
const RECENT_DELIVERIES: usize = 200;

/// What one channel carried since the start.
#[derive(Clone, Debug, Default, Serialize)]
pub struct ChannelCounts {
    pub published: u64,
    pub delivered: u64,
    pub last_at: i64,
}

/// One thing that was told, and how many got it.
#[derive(Clone, Debug, Serialize)]
pub struct Delivery {
    pub channel: String,
    pub event: String,
    pub delivered: usize,
    pub dropped: usize,
    pub failed: usize,
    pub at: DateTime<Utc>,
}

impl Hub {
    /// Remembers that something was told on a channel.
    pub fn saw(&self, name: &str, event: &str, delivered: usize, dropped: usize) {
        let now = Utc::now();
        let mut seen = held(&self.seen);
        if seen.len() >= MOST_CHANNELS_COUNTED && !seen.contains_key(name) {
            let old = now.timestamp() - 3600;
            seen.retain(|_, s| s.last_at > old);
        }
        if seen.len() < MOST_CHANNELS_COUNTED || seen.contains_key(name) {
            let s = seen.entry(name.to_owned()).or_default();
            *s = ChannelCounts {
                published: s.published + 1,
                delivered: s.delivered + delivered as u64,
                last_at: now.timestamp(),
            };
        }
        drop(seen);
        let mut recent = held(&self.recent);
        if recent.len() == RECENT_DELIVERIES {
            recent.pop_front();
        }
        recent.push_back(Delivery {
            channel: name.into(),
            event: event.into(),
            delivered,
            dropped,
            failed: 0,
            at: now,
        });
    }

    /// What each channel carried.
    pub fn seen(&self) -> HashMap<String, ChannelCounts> {
        held(&self.seen).clone()
    }

    /// The last things told, the newest first.
    pub fn recent(&self) -> Vec<Delivery> {
        held(&self.recent).iter().rev().cloned().collect()
    }
}
