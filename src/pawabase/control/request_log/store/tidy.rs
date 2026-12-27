//! Letting go of what is old.

use crate::engine::{App, Result};
use ax1s_db::Sql;

/// What is deleted, one statement at a time.
///
/// Requests and lines are kept for a week, and at most a million of each. The counts are much
/// smaller, so they stay longer.
const OLD: [&str; 8] = [
    "DELETE FROM control.requests WHERE at < now() - interval '7 days'
        OR id < (SELECT max(id) - 1000000 FROM control.requests)",
    "DELETE FROM control.lines WHERE ts < now() - interval '7 days'
        OR id < (SELECT max(id) - 1000000 FROM control.lines)",
    "DELETE FROM control.minutes WHERE minute < now() - interval '30 days'",
    "DELETE FROM control.sums WHERE bucket < now() - interval '90 days'",
    "DELETE FROM control.dims WHERE bucket < now() - interval '31 days'",
    "DELETE FROM control.metrics WHERE ts < now() - interval '7 days'",
    "DELETE FROM control.error_groups WHERE last_seen < now() - interval '30 days'",
    "DELETE FROM control.detections WHERE closed_at < now() - interval '30 days'",
];

pub async fn tidy(app: &App) -> Result<()> {
    let db = &app.db;
    for statement in OLD {
        db.run(Sql::raw(statement)).await?;
    }
    Ok(())
}
