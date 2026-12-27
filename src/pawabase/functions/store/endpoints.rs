//! The rows of the addresses webhooks are sent to.

use crate::engine::{App, Error, Result};
use ax1s_db::{Record, Sql};
use serde_json::Value;

/// An address as Studio shows it. Its secret and its headers' values are not in it.
pub const ENDPOINT: &str = "jsonb_build_object('id', e.id, 'name', e.name, 'headers', \
             e.header_names, 'old_until', CASE WHEN e.old_until > now() THEN e.old_until END, \
             'url', e.url, 'events', e.events, 'description', e.description, 'enabled', \
             e.enabled, 'created_at', e.created_at, 'failing_since', e.failing_since, \
             'off_reason', e.off_reason)";
/// One address, by its id or its name.
pub async fn find_endpoint(app: &App, id: &str) -> Result<Value> {
    Ok(app
        .db
        .maybe::<Record>(Sql::numbered(
            format!("SELECT {ENDPOINT} FROM fn.endpoints e WHERE id = $1 OR name = $1"),
            &[&id],
        ))
        .await?
        .ok_or_else(|| Error::not_found("There is no such webhook."))?
        .get(0))
}
