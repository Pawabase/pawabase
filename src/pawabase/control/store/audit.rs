//! Reading the audit log. Every change writes to it through `crate::engine::app::audit`.

use crate::engine::Result;
use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use serde_json::{Value, json};

/// One page of changes, newest first, and how many there are in all.
///
/// `action` is how the action starts, `actor` a part of who did it, `text` a part of what it was
/// done to or of the action.
pub async fn list(
    client: &impl GenericClient,
    action: Option<&str>,
    actor: Option<&str>,
    text: Option<&str>,
    limit: i64,
    offset: i64,
) -> Result<(Vec<Value>, i64)> {
    let rows = client
        .query(
            "SELECT id, at, actor, action, target, details, ip, count(*) OVER ()
            FROM pb.audit
            WHERE ($1::text IS NULL OR action LIKE $1 || '%')
                AND ($2::text IS NULL
                    OR position(lower($2) IN lower(coalesce(actor, ''))) > 0)
                AND ($3::text IS NULL
                    OR position(lower($3) IN lower(target || ' ' || action)) > 0)
            ORDER BY id DESC LIMIT $4 OFFSET $5",
            &[&action, &actor, &text, &limit, &offset],
        )
        .await?;
    let total = rows.first().map_or(0, |row| row.get(7));
    let data = rows
        .iter()
        .map(|row| {
            json!({
                "id": row.get::<_, i64>(0),
                "at": row.get::<_, DateTime<Utc>>(1),
                "actor": row.get::<_, Option<String>>(2),
                "action": row.get::<_, String>(3),
                "target": row.get::<_, String>(4),
                "details": row.get::<_, Value>(5),
                "ip": row.get::<_, Option<String>>(6),
            })
        })
        .collect();
    Ok((data, total))
}
