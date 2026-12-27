//! Reading the request log. [`crate::control::request_log`] is what writes it.

use crate::engine::Result;
use ax1s_db::{Executor, Record, Sql};
use chrono::{DateTime, Utc};
use serde_json::{Value, json};

/// Which lines of the log to give.
pub struct Wanted<'a> {
    /// Only lines older than the one with this id.
    pub before: Option<i64>,
    pub since: Option<DateTime<Utc>>,
    /// The lowest and highest status, both included.
    pub status: (i32, i32),
    /// A second lower end, for "only errors".
    pub at_least: i32,
    pub service: Option<&'a str>,
    pub method: Option<&'a str>,
    /// Looked for in the path, the person, the address, the error and the request's id.
    pub text: Option<&'a str>,
    pub limit: i64,
}

pub async fn list(db: &dyn Executor, wanted: &Wanted<'_>) -> Result<Vec<Value>> {
    let (low, high) = wanted.status;
    let rows = db
        .all::<Record>(Sql::numbered(
            // A filter that was not asked for is NULL, and lets every line through.
            "SELECT id, at, method, path, status, ms, ip, actor, error, service, request, agent
            FROM control.requests
            WHERE ($1::bigint IS NULL OR id < $1)
                AND ($2::timestamptz IS NULL OR at >= $2)
                AND status BETWEEN $3 AND $4
                AND status >= $5
                AND ($6::text IS NULL OR service = $6)
                AND ($7::text IS NULL OR method = upper($7))
                AND ($8::text IS NULL OR position(lower($8) IN lower(
                    path || ' ' || coalesce(actor, '') || ' ' || coalesce(ip, '') || ' '
                    || coalesce(error, '') || ' ' || request)) > 0)
            ORDER BY id DESC
            LIMIT $9",
            &[
                &wanted.before,
                &wanted.since,
                &low,
                &high,
                &wanted.at_least,
                &wanted.service,
                &wanted.method,
                &wanted.text,
                &wanted.limit,
            ],
        ))
        .await?;
    Ok(rows
        .iter()
        .map(|row| {
            json!({
                // As text: a number this large is not exact in JavaScript.
                "id": row.get::<_, i64>(0).to_string(),
                "at": row.get::<_, DateTime<Utc>>(1),
                "method": row.get::<_, String>(2),
                "path": row.get::<_, String>(3),
                "status": row.get::<_, i32>(4),
                "ms": row.get::<_, i32>(5),
                "ip": row.get::<_, Option<String>>(6),
                "actor": row.get::<_, Option<String>>(7),
                "error": row.get::<_, Option<String>>(8),
                "service": row.get::<_, String>(9),
                "request": row.get::<_, String>(10),
                "agent": row.get::<_, Option<String>>(11),
            })
        })
        .collect())
}
