//! Webhooks: what is sent to other services, and what they send here.
//!
//! The functions part owns both ways and does the changes. Studio's lists are read straight from its tables, because the pages want counts of the last day
//! beside every address, in one question.

use crate::engine::{Error, Result};
use serde_json::Value;

use crate::studio::answer::{Answer, nothing};
use crate::studio::client::Studio;
use crate::studio::jobs;
use crate::studio::request::Asked;

mod incoming;
mod outgoing;
mod received;

/// `/studio/api/platform/webhooks…`, `webhook-deliveries…`, `incoming-webhooks…` and `received-webhooks…`.
pub async fn answer(
    studio: &Studio,
    method: &str,
    parts: &[&str],
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    if !studio.app.settings.functions.on {
        return Err(Error::unavailable("Webhooks are turned off on this server."));
    }
    match (method, parts) {
        // what is sent
        ("GET", ["webhooks"]) => outgoing::list(studio).await,
        ("POST", ["webhooks"]) => outgoing::create(studio, body).await,
        ("GET", ["webhooks", name]) => Ok(outgoing::out(studio, name).await?.into()),
        ("PATCH" | "PUT", ["webhooks", name]) => outgoing::change(studio, name, body).await,
        ("DELETE", ["webhooks", name]) => outgoing::remove(studio, name).await,
        ("POST", ["webhooks", name, "secret"]) => outgoing::new_secret(studio, name).await,
        ("POST", ["webhooks", name, "test"]) => outgoing::test(studio, name).await,
        (_, ["webhook-deliveries", rest @ ..]) => {
            jobs::answer(studio, "webhook", method, rest, query, body).await
        }
        // the addresses others send to
        ("GET", ["incoming-webhooks"]) => incoming::list(studio).await,
        ("POST", ["incoming-webhooks"]) => incoming::create(studio, body).await,
        ("GET", ["incoming-webhooks", name]) => Ok(incoming::incoming(studio, name).await?.into()),
        ("PATCH" | "PUT", ["incoming-webhooks", name]) => {
            incoming::change(studio, name, body).await
        }
        ("DELETE", ["incoming-webhooks", name]) => incoming::remove(studio, name).await,
        // the messages that came
        ("GET", ["received-webhooks"]) => received::list(studio, query).await,
        ("GET", ["received-webhooks", "timeline"]) => received::timeline(studio, query).await,
        ("POST", ["received-webhooks", "replay"]) => received::replay(studio, body).await,
        ("GET", ["received-webhooks", id]) => received::one(studio, id).await,
        ("POST", ["received-webhooks", id, "again"]) => received::run_again(studio, id, body).await,
        _ => Err(nothing()),
    }
}
