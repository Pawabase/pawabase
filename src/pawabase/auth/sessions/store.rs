//! Sessions in the database: ending them and listing them.
//!
//! An access token works without asking the database, so ending a session takes two steps: the row
//! is marked here, and after the commit [`Svc::ended`] has the token refused everywhere.

use crate::engine::Result;
use deadpool_postgres::GenericClient;
use serde_json::{Value, json};
use tokio_postgres::types::ToSql;

use crate::auth::service::Svc;

/// Sessions that ended in the database, whose tokens still have to be refused: see [`Svc::ended`].
#[derive(Default)]
#[must_use]
pub struct Ended {
    pub sessions: Vec<String>,
    longest: i64,
}

impl Svc {
    /// Tells everyone that these sessions are over: their tokens stop working now. Call it once the
    /// change is committed, and with no connection held.
    pub async fn ended(&self, over: Ended) -> Result<()> {
        self.app.end_sessions(&over.sessions, over.longest).await
    }
}

/// Ends the sessions a condition holds for. `which` is SQL of ours, never text from a request.
pub async fn end(
    client: &impl GenericClient,
    which: &str,
    params: &[&(dyn ToSql + Sync)],
) -> Result<Ended> {
    let rows = client
        .query(
            &format!(
                "UPDATE auth.sessions SET ended_at = now() \
                    WHERE ended_at IS NULL AND {which} \
                    RETURNING id, greatest(0, ceil(extract(epoch FROM token_until - \
                    now())))::bigint"
            ),
            params,
        )
        .await?;
    Ok(Ended {
        sessions: rows.iter().map(|row| row.get(0)).collect(),
        longest: rows.iter().map(|row| row.get(1)).max().unwrap_or(0),
    })
}

/// Ends all of someone's sessions.
pub async fn end_all(client: &impl GenericClient, user: &str) -> Result<Ended> {
    end(client, "user_id = $1", &[&user]).await
}

/// One person's sessions, newest first. `current` is marked as the one that is asking.
pub async fn list(
    client: &impl GenericClient,
    user: &str,
    current: Option<&str>,
) -> Result<Vec<Value>> {
    Ok(client
        .query(
            "SELECT id, method, aal, ip, user_agent, created_at, refreshed_at \
                FROM auth.sessions WHERE user_id = $1 \
                AND ended_at IS NULL AND expires_at > now() \
                ORDER BY refreshed_at DESC LIMIT 200",
            &[&user],
        )
        .await?
        .iter()
        .map(|row| {
            let id: String = row.get(0);
            json!({
                "current": Some(id.as_str()) == current,
                "id": id,
                "method": row.get::<_, String>(1),
                "aal": row.get::<_, String>(2),
                "ip": row.get::<_, Option<String>>(3),
                "user_agent": row.get::<_, Option<String>>(4),
                "created_at": row.get::<_, chrono::DateTime<chrono::Utc>>(5),
                "last_refreshed_at": row.get::<_, chrono::DateTime<chrono::Utc>>(6),
            })
        })
        .collect())
}
