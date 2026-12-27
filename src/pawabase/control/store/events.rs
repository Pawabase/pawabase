//! Reading the project's events. Parts write them through `crate::engine::events`.

use crate::engine::Result;
use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use serde_json::{Value, json};

/// Which events to give.
pub enum Kind<'a> {
    Any,
    /// Only this one, by its whole name.
    Is(&'a str),
    /// All whose names start so: `orders.`
    StartsWith(&'a str),
}

/// Events, newest first, and what to send as `before` for the page after this one.
pub async fn list(
    client: &impl GenericClient,
    before: Option<i64>,
    kind: Kind<'_>,
    limit: i64,
) -> Result<(Vec<Value>, Option<String>)> {
    let (exact, prefix) = match kind {
        Kind::Any => (None, None),
        Kind::Is(name) => (Some(name), None),
        Kind::StartsWith(start) => (None, Some(start)),
    };
    let rows = client
        .query(
            "SELECT seq, id, type, data, actor, created_at, sent_at FROM pb.events
            WHERE ($1::bigint IS NULL OR seq < $1)
                AND ($2::text IS NULL OR type = $2)
                AND ($3::text IS NULL OR starts_with(type, $3))
            ORDER BY seq DESC LIMIT $4",
            &[&before, &exact, &prefix, &limit],
        )
        .await?;
    let next = if rows.len() as i64 == limit {
        rows.last().map(|row| row.get::<_, i64>(0).to_string())
    } else {
        None
    };
    let data = rows
        .iter()
        .map(|row| {
            json!({
                "id": row.get::<_, String>(1),
                "type": row.get::<_, String>(2),
                "data": row.get::<_, Value>(3),
                "actor": row.get::<_, Option<String>>(4),
                "at": row.get::<_, DateTime<Utc>>(5),
                "sent_at": row.get::<_, Option<DateTime<Utc>>>(6),
            })
        })
        .collect();
    Ok((data, next))
}
