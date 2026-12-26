//! The project's API keys, without the keys: only what may be shown of them.
//!
//! Making a key and recognising one is the kernel's work (`kernel::keys`).

use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use kernel::Result;
use serde_json::{Value, json};

/// The keys that work, newest first.
pub async fn list(client: &impl GenericClient) -> Result<Vec<Value>> {
    let rows = client
        .query(
            "SELECT id, name, kind, shown, created_at, created_by FROM pb.api_keys
            WHERE revoked_at IS NULL ORDER BY created_at DESC LIMIT 500",
            &[],
        )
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
pub async fn shown(client: &impl GenericClient, id: &str) -> Result<String> {
    let row = client
        .query_one("SELECT shown FROM pb.api_keys WHERE id = $1", &[&id])
        .await?;
    Ok(row.get(0))
}

/// Ends a key and gives back its name. `None` when there is no such key, or it had ended already.
pub async fn revoke(client: &impl GenericClient, id: &str) -> Result<Option<String>> {
    let row = client
        .query_opt(
            "UPDATE pb.api_keys SET revoked_at = now()
            WHERE id = $1 AND revoked_at IS NULL RETURNING name",
            &[&id],
        )
        .await?;
    Ok(row.map(|row| row.get(0)))
}
