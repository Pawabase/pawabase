//! Functions, what starts them, their values and the events they hear.
//!
//! Changes go through the functions part's own API. The lists are read from its tables, with counts the pages want beside each function.

use crate::engine::{Error, Result};
use serde_json::Value;

use crate::studio::answer::{Answer, nothing};
use crate::studio::client::Studio;
use crate::studio::jobs;
use crate::studio::request::Asked;

mod definitions;
mod events;
mod runs;
mod triggers;
mod values;

/// `/studio/api/platform/functions…`, `triggers…`, `function-jobs…`, `function-events…` and `function-values…`.
pub async fn answer(
    studio: &Studio,
    method: &str,
    parts: &[&str],
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    if !studio.app.settings.functions.on {
        return Err(Error::unavailable("Functions are turned off on this server."));
    }
    match (method, parts) {
        // the functions themselves
        ("GET", ["functions"]) => definitions::list(studio).await,
        ("POST", ["functions"]) => definitions::create(studio, body).await,
        ("GET", ["functions", name]) => Ok(definitions::one(studio, name).await?.into()),
        ("PATCH", ["functions", name]) => definitions::update(studio, name, body).await,
        ("DELETE", ["functions", name]) => definitions::remove(studio, name).await,
        ("POST", ["functions", name, "try"]) => runs::attempt(studio, name, body).await,
        // their versions
        ("GET", ["functions", name, "versions"]) => definitions::versions(studio, name).await,
        ("GET", ["functions", name, "versions", version]) => {
            definitions::version(studio, name, version).await
        }
        ("POST", ["functions", name, "versions", version, "restore"]) => {
            definitions::restore(studio, name, version).await
        }
        // what they did
        ("GET", ["functions", name, "runs"]) => runs::list(studio, name, query).await,
        ("GET", ["functions", name, "timeline"]) => runs::timeline(studio, name, query).await,
        (_, ["function-jobs", rest @ ..]) => {
            jobs::answer(studio, "function", method, rest, query, body).await
        }
        // what starts them
        ("POST", ["functions", name, "triggers"]) => triggers::create(studio, name, body).await,
        ("GET", ["triggers"]) => triggers::list(studio, query).await,
        (_, ["triggers", id]) => triggers::one(studio, method, id, body).await,
        ("POST", ["triggers", id, "run"]) => triggers::run(studio, id, body).await,
        // the events of the project
        ("GET", ["function-events"]) => events::list(studio, query).await,
        ("POST", ["function-events"]) => events::send(studio, body).await,
        ("GET", ["function-events", id]) => events::one(studio, id).await,
        // what they find in `env`
        ("GET", ["function-values"]) => values::list(studio).await,
        ("PUT", ["function-values", name]) => values::set(studio, name, body).await,
        ("DELETE", ["function-values", name]) => values::remove(studio, name).await,
        _ => Err(nothing()),
    }
}
