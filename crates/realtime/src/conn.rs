//! One listener: a WebSocket or an event stream. What it is sent waits in a queue with an end; whoever reads too slowly is dropped and holds up nobody.

use std::{collections::HashMap, sync::{Arc, Mutex, OnceLock, RwLock, atomic::{AtomicUsize, Ordering}}};
use axum::extract::ws::Utf8Bytes;
use tokio::sync::mpsc;
use tokio_util::sync::CancellationToken;
use crate::{held, limits::Limits, who::Who};

/// The codes a client sees when it is closed. The TypeScript client stops at 4001, refreshes its token at 4003, and connects again after the others.
pub mod code {
    pub const NO_KEY: u16 = 4001;
    pub const TOKEN: u16 = 4003;
    pub const TOO_FAST: u16 = 4008;
    pub const TOO_SLOW: u16 = 4009;
    pub const FULL: u16 = 4429;
}
#[derive(Clone, Debug)] pub struct Close(pub u16, pub String);

pub struct Conn {
    pub id: String,
    pub since: chrono::DateTime<chrono::Utc>,
    /// Frames it was sent.
    pub sent: std::sync::atomic::AtomicU64,
    who: RwLock<Arc<Who>>,
    out: mpsc::Sender<Utf8Bytes>,
    waiting: AtomicUsize,
    most_waiting: usize,
    why: OnceLock<Close>,
    pub closed: CancellationToken,
    /// Channels it is on.
    pub channels: Mutex<Vec<String>>,
    /// Live queries it holds: what they read, by its own name for them.
    pub queries: Mutex<HashMap<String, crate::live::Asked>>,
    /// What it was counted under.
    pub counted: Mutex<Vec<String>>,
}
impl Conn {
    pub fn new(who: Who, limits: &Limits) -> (Arc<Self>, Queue) {
        let (out, rx) = mpsc::channel(limits.queue);
        let conn = Arc::new(Self {
            id: kernel::id(), since: chrono::Utc::now(), sent: Default::default(), who: RwLock::new(Arc::new(who)), out, waiting: AtomicUsize::new(0), most_waiting: limits.queue_bytes, why: OnceLock::new(), closed: CancellationToken::new(),
            channels: Mutex::default(), queries: Mutex::default(), counted: Mutex::default(),
        });
        (conn.clone(), Queue { conn, rx })
    }
    pub fn who(&self) -> Arc<Who> { self.who.read().unwrap_or_else(|e| e.into_inner()).clone() }
    pub fn set_who(&self, who: Who) { *self.who.write().unwrap_or_else(|e| e.into_inner()) = Arc::new(who); }
    /// Never waits. One frame larger than the whole queue still goes to a reader that has nothing waiting.
    pub fn send(&self, frame: &Utf8Bytes) -> bool {
        if self.closed.is_cancelled() { return false; }
        let before = self.waiting.fetch_add(frame.len(), Ordering::AcqRel);
        if before > 0 && before + frame.len() > self.most_waiting || self.out.try_send(frame.clone()).is_err() { self.close(code::TOO_SLOW, "messages were read too slowly"); return false; }
        self.sent.fetch_add(1, Ordering::Relaxed);
        true
    }
    pub fn pending(&self) -> usize { self.out.max_capacity() - self.out.capacity() }
    pub fn say(&self, frame: serde_json::Value) -> bool { self.send(&frame.to_string().into()) }
    /// The first reason is the one told.
    pub fn close(&self, code: u16, why: impl Into<String>) { let _ = self.why.set(Close(code, why.into())); self.closed.cancel(); }
    pub fn why(&self) -> Option<Close> { self.why.get().cloned() }
    pub fn is_on(&self, channel: &str) -> bool { held(&self.channels).iter().any(|c| c == channel) }
}
/// The reading end of a connection's queue.
pub struct Queue { pub conn: Arc<Conn>, rx: mpsc::Receiver<Utf8Bytes> }
impl Queue {
    /// The next frame, or nothing once the connection is closed.
    pub async fn next(&mut self) -> Option<Utf8Bytes> {
        let frame = tokio::select! { biased; _ = self.conn.closed.cancelled() => return None, frame = self.rx.recv() => frame? };
        self.conn.waiting.fetch_sub(frame.len(), Ordering::AcqRel);
        Some(frame)
    }
}
