//! One listener: a WebSocket or an event stream.
//!
//! What it is sent waits in a queue with an end. Whoever reads too slowly is dropped, and holds
//! up nobody.

use std::{
    collections::HashMap,
    sync::{
        Arc, Mutex, OnceLock, RwLock,
        atomic::{AtomicU64, AtomicUsize, Ordering},
    },
};

use axum::extract::ws::Utf8Bytes;
use chrono::{DateTime, Utc};
use tokio::sync::mpsc;
use tokio_util::sync::CancellationToken;

use crate::realtime::{
    connections::{close_codes, identity::Identity},
    limits::Limits,
    live::query::LiveQuery,
    locks::held,
};

/// Why a connection was closed: a code, and words for a person.
#[derive(Clone, Debug)]
pub struct CloseReason(pub u16, pub String);

/// One listener. Shared by the task that reads, the one that writes, and the hub.
pub struct Connection {
    pub id: String,
    pub since: DateTime<Utc>,
    /// Frames it was sent.
    pub sent: AtomicU64,
    pub(crate) who: RwLock<Arc<Identity>>,
    pub(crate) out: mpsc::Sender<Utf8Bytes>,
    waiting: AtomicUsize,
    most_waiting: usize,
    pub(crate) why: OnceLock<CloseReason>,
    pub closed: CancellationToken,
    /// Channels it is on.
    pub channels: Mutex<Vec<String>>,
    /// Live queries it holds: what they read, by its own name for them.
    pub queries: Mutex<HashMap<String, LiveQuery>>,
    /// What it was counted under.
    pub counted: Mutex<Vec<String>>,
}

impl Connection {
    /// A connection, and the end of its queue that is read.
    pub fn new(who: Identity, limits: &Limits) -> (Arc<Self>, OutgoingQueue) {
        let (out, rx) = mpsc::channel(limits.queue);
        let conn = Arc::new(Self {
            id: crate::engine::id(),
            since: Utc::now(),
            sent: Default::default(),
            who: RwLock::new(Arc::new(who)),
            out,
            waiting: AtomicUsize::new(0),
            most_waiting: limits.queue_bytes,
            why: OnceLock::new(),
            closed: CancellationToken::new(),
            channels: Mutex::default(),
            queries: Mutex::default(),
            counted: Mutex::default(),
        });
        (conn.clone(), OutgoingQueue { conn, rx })
    }

    /// Who is on it now.
    pub fn who(&self) -> Arc<Identity> {
        self.who.read().unwrap_or_else(|e| e.into_inner()).clone()
    }

    /// Puts someone else on it.
    pub fn set_who(&self, who: Identity) {
        *self.who.write().unwrap_or_else(|e| e.into_inner()) = Arc::new(who);
    }

    /// Puts a frame in the queue, and never waits. `false` when it did not go in; the connection
    /// is then closed.
    ///
    /// One frame larger than the whole queue still goes to a reader that has nothing waiting.
    pub fn send(&self, frame: &Utf8Bytes) -> bool {
        if self.closed.is_cancelled() {
            return false;
        }
        let before = self.waiting.fetch_add(frame.len(), Ordering::AcqRel);
        if before > 0 && before + frame.len() > self.most_waiting
            || self.out.try_send(frame.clone()).is_err()
        {
            self.close(close_codes::TOO_SLOW, "messages were read too slowly");
            return false;
        }
        self.sent.fetch_add(1, Ordering::Relaxed);
        true
    }

    /// Frames that wait to be written.
    pub fn pending(&self) -> usize {
        self.out.max_capacity() - self.out.capacity()
    }

    /// Sends a value as JSON.
    pub fn say(&self, frame: serde_json::Value) -> bool {
        self.send(&frame.to_string().into())
    }

    /// Closes it. The first reason is the one told.
    pub fn close(&self, code: u16, why: impl Into<String>) {
        let _ = self.why.set(CloseReason(code, why.into()));
        self.closed.cancel();
    }

    /// Why it was closed, if it was.
    pub fn why(&self) -> Option<CloseReason> {
        self.why.get().cloned()
    }

    /// Whether it is on this channel.
    pub fn is_on(&self, channel: &str) -> bool {
        held(&self.channels).iter().any(|c| c == channel)
    }
}

/// The reading end of a connection's queue.
pub struct OutgoingQueue {
    pub conn: Arc<Connection>,
    rx: mpsc::Receiver<Utf8Bytes>,
}

impl OutgoingQueue {
    /// The next frame, or nothing once the connection is closed.
    pub async fn next(&mut self) -> Option<Utf8Bytes> {
        let frame = tokio::select! {
            biased;
            _ = self.conn.closed.cancelled() => return None,
            frame = self.rx.recv() => frame?,
        };
        self.conn.waiting.fetch_sub(frame.len(), Ordering::AcqRel);
        Some(frame)
    }
}
