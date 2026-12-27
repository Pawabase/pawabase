//! The project's API keys, without the keys: only what may be shown of them.
//!
//! Making a key and recognising one is the engine's work (`crate::engine::keys`).

use crate::engine::Result;
use ax1s_db::{Executor, Record, sql};
use chrono::{DateTime, Utc};
use serde_json::{Value, json};

/// The keys that work, newest first.
pub async fn list(db: &dyn Executor) -> Result<Vec<Value>> {
    let rows = db
        .all::<Record>(sql!(
            "SELECT id, name, kind, shown, created_at, created_by FROM pb.api_keys
            WHERE revoked_at IS NULL ORDER BY created_at DESC LIMIT 500"
        ))
        .await?;
    Ok(rows
        .iter()
        .map(|row| {
            json!({
                "id": row.get::<_, String>(0),
                "name": row.get::<_, String>(1),
                "kind": row.get::<_, String>(2),
                "shown": row.get::<_, String>(3),
                "created_at": row.get::<_, DateTime<Utc>>(4),
                "created_by": row.get::<_, Option<String>>(5),
            })
        })
        .collect())
}

/// The part of a key that may be shown, to tell it from others.
pub async fn shown(db: &dyn Executor, id: &str) -> Result<String> {
    let row = db.one::<Record>(sql!("SELECT shown FROM pb.api_keys WHERE id = {id}")).await?;
    Ok(row.get(0))
}

/// Ends a key and gives back its name. `None` when there is no such key, or it had ended already.
pub async fn revoke(db: &dyn Executor, id: &str) -> Result<Option<String>> {
    let row = db
        .maybe::<Record>(sql!(
            "UPDATE pb.api_keys SET revoked_at = now()
            WHERE id = {id} AND revoked_at IS NULL RETURNING name"
        ))
        .await?;
    Ok(row.map(|row| row.get(0)))
}
