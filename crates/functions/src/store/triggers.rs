//! The rows of triggers.

use kernel::{App, Error, Result};
use serde_json::Value;

/// A trigger as Studio shows it, with its last run.
pub const TRIGGER: &str = "jsonb_build_object('id', t.id, 'function', t.function, \
             'kind', t.kind, 'event', t.event, 'cron', t.cron, 'every', t.every, 'timezone', \
             t.timezone, 'data', t.data, 'enabled', t.enabled, 'next_at', CASE WHEN t.enabled \
             THEN t.next_at END,
    'created_at', t.created_at, 'last_run', (SELECT jsonb_build_object('id', j.id, \
             'state', j.state, 'at', j.created_at, 'error', j.error) FROM pb.jobs j WHERE j.id \
             = t.last_job))";
/// One trigger of a function.
pub async fn find_trigger(app: &App, name: &str, id: &str) -> Result<Value> {
    Ok(readable(
        app.db()
            .await?
            .query_opt(
                &format!("SELECT {TRIGGER} FROM fn.triggers t WHERE t.id = $1 AND t.function = $2"),
                &[&id, &name],
            )
            .await?
            .ok_or_else(|| Error::not_found("There is no such trigger."))?
            .get(0),
    ))
}

/// Writes how often a schedule runs the way people do: `5m`, not 300.
fn readable(mut row: Value) -> Value {
    if let Some(s) = row["every"].as_i64() {
        row["every"] = [(86400, "d"), (3600, "h"), (60, "m")]
            .iter()
            .find(|(unit, _)| s % unit == 0)
            .map_or_else(
                || format!("{s}s"),
                |(unit, name)| format!("{}{name}", s / unit),
            )
            .into();
    }
    row
}

/// The same for every row of a page.
pub fn readable_page(mut list: Value) -> Value {
    if let Some(rows) = list["data"].as_array_mut() {
        for row in rows {
            *row = readable(row.take());
        }
    }
    list
}
