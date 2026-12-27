//! Runs the queries that were put together, and notes each in the trace.
//!
//! Statements are prepared once per connection and kept. The same question with other values is
//! the same text, so it is planned only once.

use ax1s_db::{Executor, Record};
use std::time::Instant;

use crate::engine::{Result, trace};

use crate::tables::query::builder::QueryBuilder;

/// Runs a query that gives one text, or nothing.
pub async fn query_text(
    db: &dyn Executor,
    sql: &str,
    asking: &QueryBuilder<'_>,
) -> Result<Option<String>> {
    let began = Instant::now();
    let found = db.maybe::<Record>(asking.params.query(sql)).await;
    trace::query(
        "data",
        sql,
        began,
        found.as_ref().ok().map(|r| usize::from(r.is_some())),
        found.is_ok(),
    );
    Ok(found?.map(|r| r.get(0)))
}

/// Runs a query that always gives one row.
pub(crate) async fn query_one_row(
    db: &dyn Executor,
    sql: &str,
    asking: &QueryBuilder<'_>,
) -> Result<Record> {
    let began = Instant::now();
    let found = db.one::<Record>(asking.params.query(sql)).await;
    trace::query("data", sql, began, found.as_ref().ok().map(|_| 1), found.is_ok());
    Ok(found?)
}
