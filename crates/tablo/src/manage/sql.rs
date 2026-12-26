use std::{collections::HashMap, sync::Arc, time::{Duration, Instant}};
use axum::{Json, extract::{Path, Query, State}, http::StatusCode};
use futures::StreamExt;
use kernel::{Admin, App, Error, Result, app::{Changed, audit}};
use serde::Deserialize;
use serde_json::{Value, json};
use tokio_postgres::{SimpleQueryMessage, types::Type};

const MOST_ROWS: usize = 1000;
const MOST_BYTES: usize = 8 << 20;

#[derive(Deserialize)]
pub struct Run { sql: String, #[serde(default)] write: bool }
/// Runs what someone wrote, as a role that has the project's tables and nothing of ours. Without `write` nothing can change.
pub async fn run(State(app): State<Arc<App>>, ctx: Admin, Json(body): Json<Run>) -> Result<Json<Value>> {
    let sql = body.sql.trim().trim_end_matches(';').to_owned();
    if sql.is_empty() { return Err(Error::invalid("There is no SQL to run.")); }
    // a connection of its own, closed after: whatever this SQL did to it or left open goes with it
    let client = deadpool_postgres::Object::take(app.sql.get().await?);
    let began = Instant::now();
    let types: Vec<(String, Type)> = client.prepare(&sql).await.map(|s| s.columns().iter().map(|c| (c.name().to_owned(), c.type_().clone())).collect()).unwrap_or_default(); // several statements come back as text
    // also for a transaction the SQL starts itself
    if !body.write { client.batch_execute("SET default_transaction_read_only = on").await?; }
    client.batch_execute("BEGIN").await?;
    let (mut columns, mut rows, mut count, mut bytes, mut more) = (types.iter().map(|(n, t)| json!({"name": n, "type": t.name()})).collect::<Vec<_>>(), Vec::<Vec<Value>>::new(), 0u64, 0usize, false);
    {
        let answers = client.simple_query_raw(&sql).await?;
        tokio::pin!(answers);
        while let Some(message) = answers.next().await {
            match message? {
                SimpleQueryMessage::RowDescription(described) => { rows.clear(); bytes = 0; if types.is_empty() { columns = described.iter().map(|c| json!({"name": c.name()})).collect(); } }
                SimpleQueryMessage::Row(row) => {
                    if rows.len() >= MOST_ROWS || bytes > MOST_BYTES { more = true; break; }
                    rows.push((0..row.len()).map(|i| { let text = row.get(i); bytes += text.map_or(0, str::len); value(text, types.get(i).map(|t| &t.1)) }).collect());
                }
                SimpleQueryMessage::CommandComplete(n) => count = n,
                _ => {}
            }
        }
    }
    if more { count = rows.len() as u64; }
    if body.write { client.batch_execute("COMMIT").await?; }
    if body.write {
        app.changed(Changed::Catalog).await?;
        app.events.wake();
        audit(&app.db().await?, &ctx, "sql.run", "", json!({"sql": sql.chars().take(2000).collect::<String>()})).await?;
    }
    Ok(Json(json!({"columns": columns, "rows": rows, "count": count, "more": more, "ms": began.elapsed().max(Duration::from_millis(1)).as_millis() as u64})))
}
fn value(text: Option<&str>, ty: Option<&Type>) -> Value {
    let Some(text) = text else { return Value::Null };
    match ty.map(Type::name) {
        Some("bool") => json!(text == "t"),
        Some("int2" | "int4" | "float4" | "float8") => serde_json::from_str(text).unwrap_or_else(|_| json!(text)),
        // past 2^53 a browser would round it
        Some("int8") => text.parse::<i64>().ok().filter(|n| n.abs() < 1 << 53).map_or_else(|| json!(text), |n| json!(n)),
        Some("json" | "jsonb") => serde_json::from_str(text).unwrap_or_else(|_| json!(text)),
        _ => json!(text),
    }
}

pub async fn saved(State(app): State<Arc<App>>, _: Admin, Query(query): Query<HashMap<String, String>>) -> Result<Json<Value>> {
    let rows = app.db().await?.query("SELECT id, name, sql, updated_at FROM tablo.saved_queries WHERE $1 = '' OR position(lower($1) in lower(name)) > 0 ORDER BY updated_at DESC LIMIT 200", &[&query.get("q").cloned().unwrap_or_default()]).await?;
    Ok(Json(json!({"data": rows.iter().map(|r| json!({"id": r.get::<_, String>(0), "name": r.get::<_, String>(1), "sql": r.get::<_, String>(2), "updated_at": r.get::<_, chrono::DateTime<chrono::Utc>>(3)})).collect::<Vec<_>>()})))
}
#[derive(Deserialize)]
pub struct Save { id: Option<String>, name: String, sql: String }
pub async fn save(State(app): State<Arc<App>>, ctx: Admin, Json(body): Json<Save>) -> Result<Json<Value>> {
    if body.name.trim().is_empty() || body.name.len() > 200 || body.sql.len() > 200_000 { return Err(Error::invalid("A saved query needs a name of up to 200 letters.")); }
    let id = body.id.unwrap_or_else(kernel::id);
    let row = app.db().await?.query_one("INSERT INTO tablo.saved_queries (id, name, sql, created_by) VALUES ($1, $2, $3, $4) ON CONFLICT (id) DO UPDATE SET name = excluded.name, sql = excluded.sql, updated_at = now() RETURNING updated_at", &[&id, &body.name.trim(), &body.sql, &ctx.actor()]).await?;
    Ok(Json(json!({"id": id, "name": body.name.trim(), "sql": body.sql, "updated_at": row.get::<_, chrono::DateTime<chrono::Utc>>(0)})))
}
pub async fn forget(State(app): State<Arc<App>>, _: Admin, Path(id): Path<String>) -> Result<StatusCode> {
    if app.db().await?.execute("DELETE FROM tablo.saved_queries WHERE id = $1", &[&id]).await? == 0 { return Err(Error::not_found("There is no such query.")); }
    Ok(StatusCode::NO_CONTENT)
}
