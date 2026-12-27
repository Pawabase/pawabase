//! One message, as clients receive it.

use ax1s_realtime::Frame;
use chrono::{DateTime, Utc};
use serde::Serialize;
use serde_json::Value;

/// A message on a channel. `seq` is there when it was kept, and is what a client gives as
/// `since`.
#[derive(Clone, Debug, Serialize)]
pub struct Message {
    #[serde(rename = "type")]
    pub kind: &'static str,
    pub id: String,
    pub channel: String,
    pub event: String,
    pub payload: Value,
    pub from: Option<String>,
    pub sent_at: DateTime<Utc>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub seq: Option<i64>,
}

impl Message {
    /// A new message, sent now.
    pub fn new(channel: &str, event: &str, payload: Value, from: Option<String>) -> Self {
        Self {
            kind: "message",
            id: crate::engine::id(),
            channel: channel.into(),
            event: event.into(),
            payload,
            from,
            sent_at: Utc::now(),
            seq: None,
        }
    }

    /// The message as the text that goes over the wire. Made once for all listeners.
    pub fn frame(&self) -> Frame {
        serde_json::to_string(self).unwrap_or_default().into()
    }
}
