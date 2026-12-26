//! Lists: always a page at a time.

use deadpool_postgres::GenericClient;
use kernel::Result;
use serde::Deserialize;
use serde_json::{Value, json};
use tokio_postgres::types::ToSql;

/// The most rows of one page.
const MOST: i64 = 200;

/// Counting further than this costs more than it tells.
const COUNTED: i64 = 10_000;

/// Which page was asked for, and how many rows it has.
#[derive(Clone, Copy, Debug, Deserialize)]
pub struct Page {
    #[serde(default = "first")]
    pub page: i64,
    #[serde(default = "usual")]
    pub per_page: i64,
}
fn first() -> i64 {
    1
}
fn usual() -> i64 {
    50
}
/// A query's conditions, each with the value it compares to. Only values come from a request; the conditions are ours.
#[derive(Default)]
pub struct Filters {
    pub text: Vec<String>,
    pub values: Vec<Box<dyn ToSql + Sync + Send>>,
}
impl Filters {
    /// `$` in the condition is the value's place.
    pub fn add<T: ToSql + Sync + Send + 'static>(&mut self, condition: &str, value: Option<T>) {
        if let Some(value) = value {
            self.values.push(Box::new(value));
            self.text
                .push(condition.replace('$', &format!("${}", self.values.len())));
        }
    }
    /// A condition with no value of its own.
    pub fn also(&mut self, condition: &str) {
        self.text.push(condition.into());
    }
    /// All of them as one condition.
    pub fn sql(&self) -> String {
        if self.text.is_empty() {
            "true".into()
        } else {
            self.text.join(" AND ")
        }
    }
}

impl Page {
    /// `rows` selects one column of JSON called `row`, with `WHERE {}` where the conditions go; `order` puts it in order.
    pub async fn of(
        self,
        client: &impl GenericClient,
        rows: &str,
        order: &str,
        filters: &Filters,
    ) -> Result<Value> {
        let (page, per_page) = (self.page.clamp(1, 10_000), self.per_page.clamp(1, MOST));
        let query = rows.replace("{}", &filters.sql());
        let values: Vec<&(dyn ToSql + Sync)> = filters
            .values
            .iter()
            .map(|v| &**v as &(dyn ToSql + Sync))
            .collect();
        let data: Vec<Value> = client
            .query(
                &format!(
                    "SELECT row FROM ({query}) list ORDER BY {order} LIMIT {per_page} OFFSET {}",
                    (page - 1) * per_page
                ),
                &values,
            )
            .await?
            .iter()
            .map(|r| r.get(0))
            .collect();
        let total: i64 = client
            .query_one(
                &format!(
                    "SELECT count(*) FROM (SELECT 1 FROM ({query}) list LIMIT {COUNTED}) counted"
                ),
                &values,
            )
            .await?
            .get(0);
        Ok(json!({"data": data, "page": page, "per_page": per_page, "total": total}))
    }
}
