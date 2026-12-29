//! That someone's data was handed over or erased, without saying whose it was.

use ax1s_db::{Executor, Sql, sql};
use serde_json::Value;

use crate::engine::{Result, crypto::sha256, people::Person};

const VIEW: &str = "jsonb_build_object('id', id, 'kind', kind, 'status', 'done', 'subject_id', \
    subject_id, 'subject_hash', subject_hash, 'requested_by', requested_by, 'result', result, \
    'created_at', created_at, 'completed_at', created_at)";

/// One to be written down. `result` says how many of what were found or removed.
pub struct Request<'a> {
    pub kind: &'a str,
    pub who: &'a Person,
    pub by: Option<&'a str>,
    pub result: Value,
}

impl Request<'_> {
    /// Writes it down. The address is only kept as a hash: enough to answer "did you erase me?".
    pub async fn save(&self, db: &dyn Executor) -> Result<Value> {
        let hash = self.who.email.as_deref().map(sha256);
        let id = crate::engine::id();
        db.run(sql!(
            "INSERT INTO auth.data_requests (id, kind, subject_id, subject_hash, requested_by, \
                result) VALUES ({id}, {self.kind}, {self.who.id}, {hash}, {self.by}, {self.result})"
        ))
        .await?;
        Ok(db
            .value(Sql::numbered(
                format!("SELECT {VIEW} FROM auth.data_requests WHERE id = $1"),
                &[&id],
            ))
            .await?)
    }
}

/// The newest of them.
pub async fn list(db: &dyn Executor, most: i64) -> Result<Vec<Value>> {
    Ok(db
        .values(Sql::numbered(
            format!("SELECT {VIEW} FROM auth.data_requests ORDER BY id DESC LIMIT $1"),
            &[&most],
        ))
        .await?)
}
