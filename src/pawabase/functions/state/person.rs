//! What the list of calls has about one person.

use ax1s_db::sql;
use serde_json::{Map, Value, json};

use crate::engine::{
    App, Result,
    people::{Keeper, MOST_ROWS, Person},
};

/// The list of calls, as a keeper of people's data.
pub struct Called;

#[async_trait::async_trait]
impl Keeper for Called {
    async fn copy(&self, app: &App, who: &Person) -> Result<Map<String, Value>> {
        let calls: Vec<Value> = app
            .db
            .values(sql!(
                "SELECT jsonb_build_object('function', function, 'method', method, 'path', path,
                    'status', status, 'at', at) FROM fn.calls
                WHERE actor = {who.id} OR actor = {who.email} ORDER BY id DESC LIMIT {MOST_ROWS}"
            ))
            .await?;
        Ok(Map::from_iter([("function_calls".into(), json!(calls))]))
    }

    /// The calls stay, for the counts, without whose they were or what was printed.
    async fn forget(&self, app: &App, who: &Person) -> Result<Vec<(&'static str, u64)>> {
        let calls = app
            .db
            .run(sql!(
                "UPDATE fn.calls SET actor = NULL, logs = NULL, error = NULL
                WHERE actor = {who.id} OR actor = {who.email}"
            ))
            .await?;
        Ok(vec![("function_calls", calls)])
    }
}
