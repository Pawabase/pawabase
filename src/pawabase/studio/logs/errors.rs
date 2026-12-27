//! Errors that are the same one, counted together, and what somebody decided about each.

use crate::engine::{Error, Result};
use serde_json::{Value, json};

use crate::studio::answer::nothing;
use crate::studio::client::Studio;
use crate::studio::logs::search::window;
use crate::studio::request::{Asked, asked, number};

/// The errors that were seen in the span, with how often each came by the hour.
pub async fn errors(studio: &Studio, query: &Asked) -> Result<Value> {
    let (since, _) = window(query)?;
    Ok(json!({
        "data": studio.rows("SELECT to_jsonb(g) - 'fingerprint' || \
                 jsonb_build_object('recent', coalesce(h.n, 0), 'series', coalesce(h.series, \
                 '[]')) FROM control.error_groups g LEFT JOIN LATERAL (SELECT sum(n) AS n, \
                 jsonb_agg(jsonb_build_object('t', bucket, 'n', n) ORDER BY bucket) AS series FROM \
                 control.error_hours WHERE group_id = g.id AND bucket >= date_trunc('hour', \
             $2::timestamptz)) h ON true
        WHERE ($1 = 'all' OR g.status = $1) AND g.last_seen >= $2 ORDER BY g.last_seen \
                 DESC LIMIT $3", &[&asked(query, "status").unwrap_or("open"), &since, &number(query, "limit", 100, 1, 300)]).await?
    }))
}

/// Marks an error as open, resolved or ignored. A resolved one that comes again is opened by whoever writes errors down.
pub async fn change(studio: &Studio, path: &str, body: &Value) -> Result<Value> {
    let id: i64 =
        path.strip_prefix("errors/").and_then(|id| id.parse().ok()).ok_or_else(nothing)?;
    let status = body["status"]
        .as_str()
        .filter(|w| ["open", "resolved", "ignored"].contains(w))
        .ok_or_else(|| Error::invalid("status is open, resolved or ignored."))?;
    if studio
        .db()
        .await?
        .execute(
            "UPDATE control.error_groups SET status = $2, resolved_at = \
             CASE WHEN $2 = 'resolved' THEN now() END WHERE id = $1",
            &[&id, &status],
        )
        .await?
        == 0
    {
        return Err(Error::not_found("That error is not here any more."));
    }
    Ok(json!({"ok": true}))
}
