//! `/rest/v1/manage/sql`: the SQL editor in Studio.
//!
//! What runs here is whatever someone wrote. It is safe because of who runs it, not because of
//! what it says: a role that has the project's tables and nothing of ours, on a connection that
//! is thrown away.

use crate::engine::Json;
use ax1s_http::post;
use std::{
    sync::Arc,
    time::{Duration, Instant},
};

use crate::engine::{
    Admin, App, Error, Result,
    app::{Changed, audit},
};
use ax1s_db::postgres::{
    explain, forget,
    tokio_postgres::{SimpleQueryMessage, types::Type},
};
use futures::StreamExt;
use serde::Deserialize;
use serde_json::{Value, json};

/// Rows an answer has at most.
const MOST_ROWS: usize = 1000;

/// Bytes of values an answer has at most: 8 MB.
const MOST_BYTES: usize = 8 << 20;

/// SQL to run. Without `write` it cannot change anything.
#[derive(Deserialize)]
pub struct RunRequest {
    sql: String,
    #[serde(default)]
    write: bool,
}

/// `POST /sql`: runs what someone wrote, as a role that has the project's tables and nothing of
/// ours.
///
/// Without `write` nothing can change. What was run with `write` goes into the audit log.
#[post("/sql")]
pub async fn run(app: Arc<App>, ctx: Admin, Json(body): Json<RunRequest>) -> Result<Json<Value>> {
    let sql = body.sql.trim().trim_end_matches(';').to_owned();
    if sql.is_empty() {
        return Err(Error::invalid("There is no SQL to run."));
    }
    // a connection of its own, closed after: whatever this SQL did to it or left open goes with it
    let client = forget(app.sql.postgres().await?);
    let began = Instant::now();
    let types: Vec<(String, Type)> = client
        .prepare(&sql)
        .await
        .map(|s| s.columns().iter().map(|c| (c.name().to_owned(), c.type_().clone())).collect())
        .unwrap_or_default(); // several statements come back as text
    // also for a transaction the SQL starts itself
    if !body.write {
        client.batch_execute("SET default_transaction_read_only = on").await.map_err(explain)?;
    }
    client.batch_execute("BEGIN").await.map_err(explain)?;
    let (mut columns, mut rows, mut count, mut bytes, mut more) = (
        types.iter().map(|(n, t)| json!({"name": n, "type": t.name()})).collect::<Vec<_>>(),
        Vec::<Vec<Value>>::new(),
        0u64,
        0usize,
        false,
    );
    {
        let answers = client.simple_query_raw(&sql).await.map_err(explain)?;
        tokio::pin!(answers);
        while let Some(message) = answers.next().await {
            match message.map_err(explain)? {
                SimpleQueryMessage::RowDescription(described) => {
                    rows.clear();
                    bytes = 0;
                    if types.is_empty() {
                        columns = described.iter().map(|c| json!({"name": c.name()})).collect();
                    }
                }
                SimpleQueryMessage::Row(row) => {
                    if rows.len() >= MOST_ROWS || bytes > MOST_BYTES {
                        more = true;
                        break;
                    }
                    rows.push(
                        (0..row.len())
                            .map(|i| {
                                let text = row.get(i);
                                bytes += text.map_or(0, str::len);
                                read_value(text, types.get(i).map(|t| &t.1))
                            })
                            .collect(),
                    );
                }
                SimpleQueryMessage::CommandComplete(n) => count = n,
                _ => {}
            }
        }
    }
    if more {
        count = rows.len() as u64;
    }
    if body.write {
        client.batch_execute("COMMIT").await.map_err(explain)?;
    }
    if body.write {
        app.changed(Changed::Catalog).await?;
        app.events.wake();
        audit(
            &app.db,
            &ctx,
            "sql.run",
            "",
            json!({"sql": sql.chars().take(2000).collect::<String>()}),
        )
        .await?;
    }
    Ok(Json(json!({
        "columns": columns,
        "rows": rows,
        "count": count,
        "more": more,
        "ms": began.elapsed().max(Duration::from_millis(1)).as_millis() as u64,
    })))
}

/// A value as JSON. Postgres sends text here, and the type says what it is.
fn read_value(text: Option<&str>, ty: Option<&Type>) -> Value {
    let Some(text) = text else { return Value::Null };
    match ty.map(Type::name) {
        Some("bool") => json!(text == "t"),
        Some("int2" | "int4" | "float4" | "float8") => {
            serde_json::from_str(text).unwrap_or_else(|_| json!(text))
        }
        // past 2^53 a browser would round it
        Some("int8") => text
            .parse::<i64>()
            .ok()
            .filter(|n| n.abs() < 1 << 53)
            .map_or_else(|| json!(text), |n| json!(n)),
        Some("json" | "jsonb") => serde_json::from_str(text).unwrap_or_else(|_| json!(text)),
        _ => json!(text),
    }
}
