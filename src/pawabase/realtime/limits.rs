//! What one connection, one person and this server may hold.

use std::time::Duration;

/// The limits of one server. Not a project setting: the defaults fit every project so far.
#[derive(Clone, Debug)]
pub struct Limits {
    pub connections: usize,
    pub per_person: usize,
    pub per_address: usize,
    pub channels: usize,
    pub queries: usize,
    /// People shown as present on one channel.
    pub present: usize,
    pub message_bytes: usize,
    pub payload_bytes: usize,
    pub meta_bytes: usize,
    /// Messages a second one connection may send, and at once.
    pub rate: f64,
    pub burst: f64,
    /// Refused for its rate this many times in a row, a connection is closed.
    pub strikes: u32,
    /// Frames, and bytes, that may wait for a slow reader.
    pub queue: usize,
    pub queue_bytes: usize,
    pub idle: Duration,
    /// How long changes are gathered before a live query is read again.
    pub debounce: Duration,
    pub sweep: Duration,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            connections: 20_000,
            per_person: 50,
            per_address: 1_000,
            channels: 100,
            queries: 25,
            present: 1_000,
            message_bytes: 64 << 10,
            payload_bytes: 32 << 10,
            meta_bytes: 2 << 10,
            rate: 50.0,
            burst: 100.0,
            strikes: 50,
            queue: 256,
            queue_bytes: 1 << 20,
            idle: Duration::from_secs(90),
            debounce: Duration::from_millis(100),
            sweep: Duration::from_secs(2),
        }
    }
}
