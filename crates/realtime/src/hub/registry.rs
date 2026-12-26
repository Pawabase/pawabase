//! The maps of connections and channels, and what is counted about them.

use std::{
    collections::{BTreeMap, HashMap, VecDeque},
    sync::{
        Arc, Mutex, RwLock,
        atomic::{AtomicU64, Ordering},
    },
};

use serde_json::{Value, json};

use crate::{
    connections::connection::Connection,
    hub::{
        activity::{ChannelCounts, Delivery},
        presence::Member,
    },
    locks::read_lock,
};

/// One channel: who listens, and who shows themselves. Gone when the last listener leaves.
#[derive(Default)]
pub(crate) struct ChannelState {
    pub(crate) on: HashMap<String, Listener>,
    pub(crate) present: BTreeMap<String, Member>,
}

/// A connection on a channel.
pub(crate) struct Listener {
    pub(crate) conn: Arc<Connection>,
    pub(crate) sees_presence: bool,
}

/// Every connection and channel of this server.
///
/// The locks are taken in one order: `conns` or `channels` first, then what a connection holds.
/// They are never held over an `await`.
#[derive(Default)]
pub struct Hub {
    pub(crate) conns: RwLock<HashMap<String, Arc<Connection>>>,
    pub(crate) channels: RwLock<HashMap<String, ChannelState>>,
    pub(crate) counted: Mutex<HashMap<String, usize>>,
    pub messages: AtomicU64,
    pub delivered: AtomicU64,
    pub refused: AtomicU64,
    /// Messages a slow reader did not get.
    pub dropped: AtomicU64,
    /// What each channel carried since the start, and the last things that were told: for Studio.
    pub(crate) seen: Mutex<HashMap<String, ChannelCounts>>,
    pub(crate) recent: Mutex<VecDeque<Delivery>>,
}

impl Hub {
    /// Every connection.
    pub fn all(&self) -> Vec<Arc<Connection>> {
        read_lock(&self.conns).values().cloned().collect()
    }

    /// How many listen to a channel.
    pub fn on(&self, name: &str) -> usize {
        read_lock(&self.channels)
            .get(name)
            .map_or(0, |c| c.on.len())
    }

    /// Who listens to a channel.
    pub fn listeners(&self, name: &str) -> Vec<Arc<Connection>> {
        read_lock(&self.channels)
            .get(name)
            .map(|c| c.on.values().map(|on| on.conn.clone()).collect())
            .unwrap_or_default()
    }

    /// Channels in use: name, listeners, people present.
    pub fn busy(&self) -> Vec<(String, usize, usize)> {
        read_lock(&self.channels)
            .iter()
            .map(|(name, c)| (name.clone(), c.on.len(), c.present.len()))
            .collect()
    }

    /// What this server holds and did, in numbers.
    pub fn stats(&self) -> Value {
        let channels = read_lock(&self.channels);
        json!({
            "connections": read_lock(&self.conns).len(),
            "channels": channels.len(),
            "subscriptions": channels.values().map(|c| c.on.len()).sum::<usize>(),
            "messages": self.messages.load(Ordering::Relaxed),
            "delivered": self.delivered.load(Ordering::Relaxed),
            "refused": self.refused.load(Ordering::Relaxed),
            "dropped": self.dropped.load(Ordering::Relaxed),
        })
    }
}
