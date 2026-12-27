//! Buckets and the files in them.
//!
//! The storage part owns both, and every change goes through it. Bytes do not pass here: see `routes/objects.rs`.

use crate::engine::Result;
use serde_json::Value;

use crate::studio::answer::{Answer, nothing};
use crate::studio::client::Studio;
use crate::studio::request::Asked;

mod buckets;
mod folders;
mod insights;
mod objects;

pub use buckets::BUCKETS;
pub use objects::key;

/// `/studio/api/platform/buckets…` and `storage-insights`.
pub async fn answer(
    studio: &Studio,
    method: &str,
    parts: &[&str],
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    match (method, parts) {
        ("GET", ["buckets"]) => buckets::list(studio).await,
        ("POST", ["buckets"]) => buckets::create(studio, body).await,
        ("GET", ["buckets", name]) => buckets::one(studio, name).await,
        ("PUT" | "PATCH", ["buckets", name]) => buckets::save(studio, name, body).await,
        ("DELETE", ["buckets", name]) => buckets::remove(studio, name, query).await,
        // the files in one
        ("GET", ["buckets", name, "objects"]) => objects::list(studio, name, query).await,
        ("DELETE", ["buckets", name, "objects", rest @ ..]) if !rest.is_empty() => {
            objects::remove(studio, name, rest).await
        }
        ("GET", ["buckets", name, "object"]) => objects::one(studio, name, query).await,
        ("POST", ["buckets", name, "object", "move"]) => objects::rename(studio, name, body).await,
        ("POST", ["buckets", name, "folders"]) => folders::create(studio, name, body).await,
        ("DELETE", ["buckets", name, "folders"]) => {
            folders::remove(studio, name, query, body).await
        }
        // links that open one file to whoever has them
        ("GET", ["buckets", name, "shares"]) => objects::shares(studio, name, query).await,
        ("POST", ["buckets", name, "shares"]) => objects::share(studio, name, body).await,
        ("DELETE", ["buckets", name, "shares", id]) => objects::unshare(studio, name, id).await,
        ("GET", ["storage-insights"]) => insights::insights(studio).await.map(Into::into),
        _ => Err(nothing()),
    }
}
