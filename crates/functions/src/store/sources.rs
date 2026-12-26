//! The rows of the addresses webhooks are received at.

use kernel::{App, Error, Result};
use serde_json::Value;

use crate::webhooks::verify::Kind;

/// An address as Studio shows it, with where to send to. Its secret is not in it.
pub fn source_row(app: &App) -> String {
    let base = format!("{}/webhooks/v1/", app.settings.public_url)
        .replace('\'', "''")
        .replace(['{', '}'], "");
    format!(
        "jsonb_build_object('name', s.name, 'kind', s.kind, \
             'enabled', s.enabled, 'options', s.options, 'function', s.function, 'has_secret', \
             s.sealed IS NOT NULL, 'url', '{base}' || s.name, 'created_at', s.created_at,
        'last_at', (SELECT r.at FROM fn.received r WHERE r.source = s.name ORDER BY r.id \
             DESC LIMIT 1))"
    )
}

/// One address, by its name.
pub async fn find_source(app: &App, name: &str) -> Result<Value> {
    Ok(app
        .db()
        .await?
        .query_opt(
            &format!(
                "SELECT {} FROM fn.sources s WHERE s.name = $1",
                source_row(app)
            ),
            &[&name],
        )
        .await?
        .ok_or_else(|| Error::not_found(format!("No webhook called \"{name}\" is received here.")))?
        .get(0))
}

/// Reads the way of signing that is written in the database.
pub fn read_kind(text: String) -> Result<Kind> {
    serde_json::from_value(Value::String(text)).map_err(Error::internal)
}
/// The word for a way of signing, as the database has it.
pub fn kind_word(kind: Kind) -> String {
    serde_json::to_value(kind)
        .ok()
        .and_then(|v| v.as_str().map(Into::into))
        .unwrap_or_default()
}
