//! Runs the queries that were put together, and notes each in the trace.
//!
//! Statements are prepared once per connection and kept. The same question with other values is
//! the same text, so it is planned only once.

use std::time::Instant;

use deadpool_postgres::GenericClient;
use kernel::{Result, trace};
use tokio_postgres::Row;

use crate::query::builder::QueryBuilder;

/// Runs a query that gives one text, or nothing.
pub async fn query_text(
    client: &impl GenericClient,
    sql: &str,
    asking: &QueryBuilder<'_>,
) -> Result<Option<String>> {
    let began = Instant::now();
    let found = client
        .query_opt(&client.prepare_cached(sql).await?, &asking.params.refs())
        .await;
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
    client: &impl GenericClient,
    sql: &str,
    asking: &QueryBuilder<'_>,
) -> Result<Row> {
    let began = Instant::now();
    let found = client
        .query_one(&client.prepare_cached(sql).await?, &asking.params.refs())
        .await;
    trace::query(
        "data",
        sql,
        began,
        found.as_ref().ok().map(|_| 1),
        found.is_ok(),
    );
    Ok(found?)
}
