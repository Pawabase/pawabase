//! The project itself: its settings and how people sign in, API keys, secrets, what was asked of it and who changed what.

use crate::control::store::usage;
use crate::engine::{Result, scopes};
use serde_json::{Value, json};

use crate::studio::answer::{Answer, later, nothing};
use crate::studio::client::Studio;
use crate::studio::request::{Asked, number};

mod advice;
mod audit;
mod docs;
mod keys;
mod secrets;
mod settings;
mod sign_in;
mod status_page;

pub use audit::audits;

/// `/studio/api/platform/…`, for all that has no folder of its own.
pub async fn answer(
    studio: &Studio,
    method: &str,
    parts: &[&str],
    query: &Asked,
    body: Value,
) -> Result<Answer> {
    Ok(match (method, parts) {
        ("GET", ["settings"]) => settings::settings(studio).await?,
        ("PATCH", ["settings"]) => {
            if body["settings"].is_object() {
                settings::change_settings(studio, &body["settings"]).await?;
            }
            if body["auth"].is_object() {
                sign_in::change_auth(studio, &body["auth"]).await?;
            }
            settings::settings(studio).await?
        }
        // what opens the project
        ("GET", ["key-scopes"]) => scopes::catalog(),
        (_, ["keys", rest @ ..]) => return keys::keys(studio, method, rest, body).await,
        (_, ["secrets", rest @ ..]) => return secrets::secrets(studio, method, rest, body).await,
        // what happened
        ("GET", ["audit"]) => {
            json!({"data": audits(studio, number(query, "limit", 100, 1, 500)).await?})
        }
        ("GET", ["requests"]) => audit::requests(studio, query).await?,
        ("GET", ["requests", id]) => audit::request(studio, id).await?,
        ("GET", ["advisor"]) => {
            advice::advice(studio, number(query, "minutes", 60, 5, 1440)).await?
        }
        // pages about the project
        (_, ["api-docs", rest @ ..]) => docs::docs(studio, method, rest, body).await?,
        (_, ["status-page"]) => status_page::status_page(studio, method, body).await?,
        // what this server does not do: its lists are empty, and changing it says so
        ("GET", ["integrations"]) => json!({"data": []}),
        ("GET", ["imports"]) => json!({"imports": []}),
        ("GET", ["plan-usage"]) => usage::usage(&studio.app, None).await?,
        (_, ["integrations", ..]) => return Err(later("Integrations")),
        (_, ["imports", ..]) => return Err(later("Importing from another service")),
        (_, ["code", ..]) => return Err(later("The project as code")),
        _ => return Err(nothing()),
    }
    .into())
}

/// The words of a list, without empty ones. Anything that is not a list has none.
pub fn words(v: &Value) -> Vec<String> {
    v.as_array()
        .map(|a| {
            a.iter()
                .filter_map(Value::as_str)
                .map(|w| w.trim().to_owned())
                .filter(|w| !w.is_empty())
                .collect()
        })
        .unwrap_or_default()
}
