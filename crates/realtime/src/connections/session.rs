//! Takes the frames of one client, one after the other.
//!
//! Every frame with a `ref` is answered with an `ack` of the same `ref`. A refusal is always
//! answered.

use std::sync::{Arc, atomic::Ordering};

use kernel::Result;
use serde_json::{Value, json};

use crate::{
    connections::{
        close_codes,
        connection::{CloseReason, Connection},
        frames::ClientFrame,
        rate::RateBucket,
    },
    state::Realtime,
};

/// One client's conversation with the server.
pub struct Session {
    pub realtime: Arc<Realtime>,
    pub conn: Arc<Connection>,
    bucket: RateBucket,
}

impl Session {
    /// Starts with a full rate bucket.
    pub fn new(realtime: Arc<Realtime>, conn: Arc<Connection>) -> Self {
        Self {
            bucket: RateBucket::new(&realtime.limits),
            realtime,
            conn,
        }
    }

    /// Takes one frame. The error is a reason to close the connection; everything else is
    /// answered.
    pub async fn receive(&mut self, text: &str) -> Result<(), CloseReason> {
        if text.len() > self.realtime.limits.message_bytes {
            self.conn
                .say(json!({"type": "error", "error": "message_too_large"}));
            return self.pace(&Value::Null).map(|_| ());
        }
        let frame: ClientFrame = match serde_json::from_str(text) {
            Ok(frame) => frame,
            Err(error) => {
                self.conn.say(json!({
                    "type": "error",
                    "error": if error.is_data() { "invalid_message" } else { "invalid_json" },
                }));
                return self.pace(&Value::Null).map(|_| ());
            }
        };
        let to = match &frame.r#ref {
            Value::String(s) if s.len() <= 64 => frame.r#ref.clone(),
            Value::Number(_) => frame.r#ref.clone(),
            _ => Value::Null,
        };
        if !self.pace(&to)? {
            return Ok(());
        }
        match self.answer(frame, &to).await {
            Ok(Some(mut more)) => {
                if !to.is_null() {
                    more.insert("type".into(), json!("ack"));
                    more.insert("ref".into(), to);
                    more.insert("ok".into(), json!(true));
                    self.conn.say(Value::Object(more));
                }
            }
            Ok(None) => {}
            Err(error) => {
                if error.status == 403 {
                    self.realtime.hub.refused.fetch_add(1, Ordering::Relaxed);
                }
                self.refuse(&to, error.code, &error.message);
            }
        }
        Ok(())
    }

    /// Answers that something was not done, and why.
    fn refuse(&self, to: &Value, error: &str, reason: &str) {
        self.conn
            .say(json!({"type": "ack", "ref": to, "ok": false, "error": error, "reason": reason}));
    }

    /// Counts a frame. `false` when it came too fast; an error when that happened too often.
    fn pace(&mut self, to: &Value) -> Result<bool, CloseReason> {
        if self.bucket.take(&self.realtime.limits) {
            return Ok(true);
        }
        self.refuse(to, "rate_limited", "You are sending too fast.");
        if self.bucket.out(&self.realtime.limits) {
            return Err(CloseReason(
                close_codes::TOO_FAST,
                "sending too fast".into(),
            ));
        }
        Ok(false)
    }
}
