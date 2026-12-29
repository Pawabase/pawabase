//! What the request log and the server's log have about one person.

use ax1s_db::sql;
use serde_json::{Map, Value, json};

use crate::engine::{
    App, Result,
    people::{Keeper, MOST_ROWS, Person},
};

/// The logs, as a keeper of people's data.
pub struct Logs;

#[async_trait::async_trait]
impl Keeper for Logs {
    async fn copy(&self, app: &App, who: &Person) -> Result<Map<String, Value>> {
        let requests: Vec<Value> = app
            .db
            .values(sql!(
                "SELECT jsonb_build_object('at', at, 'method', method, 'path', path, 'status',
                    status, 'ms', ms, 'ip', ip, 'user_agent', agent, 'country', country)
                FROM control.requests WHERE user_id = {who.id} ORDER BY id DESC LIMIT {MOST_ROWS}"
            ))
            .await?;
        Ok(Map::from_iter([("requests".into(), json!(requests))]))
    }

    /// Requests stay, for the counts, without whose they were. Lines of the log that name someone
    /// go.
    async fn forget(&self, app: &App, who: &Person) -> Result<Vec<(&'static str, u64)>> {
        let named = who.email.as_deref().unwrap_or(&who.id);
        let requests = app
            .db
            .run(sql!(
                "UPDATE control.requests SET user_id = NULL, actor = NULL, ip = NULL, agent = NULL,
                    notes = NULL WHERE user_id = {who.id} OR lower(actor) = {named}"
            ))
            .await?;
        let lines = app
            .db
            .run(sql!(
                "DELETE FROM control.lines WHERE user_id = {who.id}
                    OR strpos(lower(message), {named}) > 0 OR strpos(lower(fields::text), {named}) > 0"
            ))
            .await?;
        app.db
            .run(sql!(
                "UPDATE control.error_groups SET sample = '{{}}', title = kind || ' (erased)'
                WHERE strpos(lower(sample::text), {named}) > 0 OR strpos(lower(title), {named}) > 0"
            ))
            .await?;
        Ok(vec![("requests", requests), ("log_lines", lines)])
    }
}
