//! Sending one message to one address. Signed as Standard Webhooks says, so receivers can check it
//! with a library they have.

mod attempt;
mod deliver;
mod endpoint;

use chrono::{DateTime, Utc};
use serde_json::{Value, json};

pub use attempt::Send;
pub use endpoint::{check_endpoint, sealed_headers};

/// What the engine's queue calls a delivery.
pub const DELIVERY_JOB: &str = "webhook";

/// Eight tries, over about a day.
pub const TRIES: i32 = 8;

/// How long to wait before each next try, in seconds.
pub const WAITS: [u64; 7] = [30, 120, 600, 1800, 7200, 21600, 43200];

/// The body of a message.
pub fn message(id: &str, kind: &str, at: DateTime<Utc>, data: &Value) -> Value {
    json!({"id": id, "type": kind, "timestamp": at, "data": data})
}
