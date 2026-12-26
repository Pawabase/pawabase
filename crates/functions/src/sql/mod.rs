//! `sql`: a function's own SQL on the project's tables, and nothing of ours.
//!
//! It runs on `app.sql`, connections that signed in as `pawabase_sql`: a role that was only
//! switched to could be switched back from. What a query leaves behind in one (settings, temporary
//! tables, an open transaction) is cleared before the next.

mod param;
mod rows;

use futures::TryStreamExt;
use kernel::{App, Error, Result};
use serde_json::{Value, json};
use tokio_postgres::error::SqlState;
use tokio_postgres::types::ToSql;

use crate::sql::param::Param;
use crate::sql::rows::read_row;

/// The most rows of one answer.
const MOST_ROWS: usize = 10_000;

/// The most of one answer, in bytes of JSON.
const LARGEST: usize = 8 << 20;

/// Runs one statement in a transaction and gives back `{rows, count}`. `cause` is what changes
/// made here are written down with.
pub async fn run(app: &App, text: &str, params: Vec<Value>, cause: &str) -> Result<Value> {
    let text = text.trim().trim_end_matches(';');
    let params: Vec<Param> = params.into_iter().map(Param).collect();
    let mut client = app.sql.get().await?;
    let tx = client.transaction().await.map_err(problem)?;
    let limit = app.settings.statement_timeout.as_millis();
    tx.batch_execute(&format!("SET LOCAL statement_timeout = {limit}"))
        .await
        .map_err(problem)?;
    tx.query("SELECT set_config('pb.context', $1, true)", &[&cause])
        .await
        .map_err(problem)?;
    let asked = tx.prepare(text).await.map_err(problem)?;
    if asked.params().len() != params.len() {
        return Err(Error::invalid(format!(
            "The query has {} values in it and was sent {}.",
            asked.params().len(),
            params.len()
        ))
        .code("sql_error"));
    }
    let answer = if asked.columns().is_empty() {
        let refs: Vec<&(dyn ToSql + Sync)> = params.iter().map(|p| p as _).collect();
        json!({"rows": [], "count": tx.execute(&asked, &refs).await.map_err(problem)?})
    } else {
        // Postgres makes the JSON; what cannot stand inside another query is read value by value
        tx.batch_execute("SAVEPOINT whole").await.map_err(problem)?;
        let (query, whole) = match tx
            .prepare(&format!("WITH q AS (\n{text}\n) SELECT to_jsonb(q) FROM q"))
            .await
        {
            Ok(query) => (query, true),
            Err(_) => {
                tx.batch_execute("ROLLBACK TO SAVEPOINT whole")
                    .await
                    .map_err(problem)?;
                (asked, false)
            }
        };
        let rows = tx
            .query_raw(&query, params.iter().map(|p| p as &(dyn ToSql + Sync)))
            .await
            .map_err(problem)?;
        let (mut rows, mut out, mut size) = (std::pin::pin!(rows), Vec::new(), 0);
        while let Some(row) = rows.try_next().await.map_err(problem)? {
            let row = if whole {
                row.try_get(0).map_err(problem)?
            } else {
                read_row(&row)?
            };
            size += row.to_string().len();
            if out.len() == MOST_ROWS || size > LARGEST {
                return Err(Error::invalid(format!(
                    "The answer is larger than {MOST_ROWS} rows or {} MB. Ask \
             for less, with LIMIT.",
                    LARGEST >> 20
                ))
                .code("too_large"));
            }
            out.push(row);
        }
        json!({"count": out.len(), "rows": out})
    };
    tx.commit().await.map_err(problem)?;
    app.events.wake();
    Ok(answer)
}

/// What Postgres says about someone's own SQL is for them to read.
pub fn problem(error: tokio_postgres::Error) -> Error {
    match error.as_db_error() {
        Some(db) if *db.code() == SqlState::QUERY_CANCELED => Error::new(
            http::StatusCode::GATEWAY_TIMEOUT,
            "too_slow",
            "The query took too long.",
        ),
        Some(db) => Error::invalid(db.message())
            .code("sql_error")
            .details(json!({"code": db.code().code(), "hint": db.hint(), "detail": db.detail()})),
        None if error.is_closed() => {
            Error::unavailable("The database closed the connection. Try again.")
        }
        None => Error::invalid(error.to_string()).code("sql_error"),
    }
}
