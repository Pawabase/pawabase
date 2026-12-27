//! Runs nobody waited for: of functions, and of messages to other services. Both are the engine's jobs, shown the same way.
//!
//! The pages of functions and of webhooks both end here; `kind` says which of the two a question is about, and no answer ever mixes them.

use crate::engine::Result;
use serde_json::Value;

use crate::studio::answer::{Answer, nothing};
use crate::studio::client::Studio;
use crate::studio::request::Asked;

mod list;
mod replay;

pub use list::{of_received, steps};

/// The addresses below a list of jobs, whatever that list is called.
pub async fn answer(
    studio: &Studio,
    kind: &'static str,
    method: &str,
    parts: &[&str],
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    match (method, parts) {
        // reading
        ("GET", []) => list::list(studio, kind, query).await,
        ("GET", ["timeline"]) => list::timeline(studio, kind, query).await,
        ("GET", [id]) => Ok(list::one(studio, kind, id).await?.into()),
        // running again
        ("POST", ["replay"]) => replay::replay_many(studio, kind, body).await,
        ("POST", [id, "again"]) => replay::replay_one(studio, kind, id, body).await,
        // one that is still in the queue
        ("POST", [id, "now"]) => replay::now(studio, kind, id).await,
        ("POST", [id, "stop"]) => replay::stop(studio, kind, id).await,
        _ => Err(nothing()),
    }
}
