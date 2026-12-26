//! Things that are only written down: reusable field sets, dashboards, and what the other parts' pages say that the server has no column for.
//!
//! Each is a JSON body under a kind and a name (`studio.kept`). Where the server owns the thing itself (a table, a policy, a channel) this holds only what
//! Studio adds to it, and the server's own word wins when the two differ.

use kernel::Result;
use serde_json::Value;

use crate::client::Studio;

/// One entry as it is given out: its body, with what the table knows about it over that.
const SHOWN: &str = "body || jsonb_build_object('id', id, 'name', name, \
             'created_at', created_at, 'updated_at', updated_at)";

impl Studio {
    /// Every entry of a kind, by name.
    pub async fn kept(&self, kind: &str) -> Result<Vec<Value>> {
        self.rows(
            &format!("SELECT {SHOWN} FROM studio.kept WHERE kind = $1 ORDER BY name LIMIT 2000"),
            &[&kind],
        )
        .await
    }
    /// One entry, by its name.
    pub async fn kept_one(&self, kind: &str, name: &str) -> Result<Option<Value>> {
        self.row(
            &format!("SELECT {SHOWN} FROM studio.kept WHERE kind = $1 AND name = $2"),
            &[&kind, &name],
        )
        .await
    }
    /// One entry, by its name or its id: links have the one or the other.
    pub async fn kept_by_key(&self, kind: &str, key: &str) -> Result<Option<Value>> {
        self.row(
            &format!("SELECT {SHOWN} FROM studio.kept WHERE kind = $1 AND (name = $2 OR id = $2)"),
            &[&kind, &key],
        )
        .await
    }
    /// Writes an entry, new or in place of the one with its name, and gives it back. What the table knows by itself is taken out of the body first.
    pub async fn keep(&self, kind: &str, name: &str, body: &Value) -> Result<Value> {
        let mut body = body.clone();
        if let Some(b) = body.as_object_mut() {
            for own in ["id", "name", "created_at", "updated_at"] {
                b.remove(own);
            }
        }
        Ok(self
            .row(
                &format!(
                    "INSERT INTO studio.kept (kind, name, id, body) VALUES ($1, \
             $2, $3, $4) ON CONFLICT (kind, name) DO UPDATE SET body = excluded.body, \
             updated_at = now() RETURNING {SHOWN}"
                ),
                &[&kind, &name, &kernel::id(), &body],
            )
            .await?
            .unwrap_or_default())
    }
    /// Deletes an entry. False when there was none.
    pub async fn forget(&self, kind: &str, name: &str) -> Result<bool> {
        Ok(self
            .db()
            .await?
            .execute(
                "DELETE FROM studio.kept WHERE kind = $1 AND name = $2",
                &[&kind, &name],
            )
            .await?
            > 0)
    }
}
