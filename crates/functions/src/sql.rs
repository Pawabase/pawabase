//! `sql`: a function's own SQL on the project's tables, and nothing of ours.
//!
//! It runs on `app.sql`, connections that signed in as `pawabase_sql`: a role that was only switched to could be switched back from. What a query leaves
//! behind in one (settings, temporary tables, an open transaction) is cleared before the next.

use bytes::BytesMut;
use futures::TryStreamExt;
use kernel::{App, Error, Result};
use serde_json::{Map, Value, json};
use tokio_postgres::{Row, error::SqlState, types::{Format, IsNull, Kind, ToSql, Type, to_sql_checked}};

const MOST_ROWS: usize = 10_000;
const LARGEST: usize = 8 << 20;

/// A value as text, whatever the query wants it as: Postgres reads it.
#[derive(Debug)]
struct Param(Value);
impl ToSql for Param {
    fn to_sql(&self, ty: &Type, out: &mut BytesMut) -> std::result::Result<IsNull, Box<dyn std::error::Error + Sync + Send>> {
        let text = match (&self.0, ty.kind()) {
            (Value::Null, _) => return Ok(IsNull::Yes),
            _ if matches!(*ty, Type::JSON | Type::JSONB) => self.0.to_string(),
            (Value::Array(list), Kind::Array(_)) => array(list),
            (Value::String(text), _) => text.clone(),
            (other, _) => other.to_string(),
        };
        out.extend_from_slice(text.as_bytes());
        Ok(IsNull::No)
    }
    fn accepts(_: &Type) -> bool { true }
    fn encode_format(&self, _: &Type) -> Format { Format::Text }
    to_sql_checked!();
}
fn array(list: &[Value]) -> String {
    let one = |value: &Value| match value {
        Value::Null => "NULL".into(),
        Value::Array(inner) => array(inner),
        other => format!("\"{}\"", other.as_str().map_or_else(|| other.to_string(), str::to_owned).replace('\\', "\\\\").replace('"', "\\\"")),
    };
    format!("{{{}}}", list.iter().map(one).collect::<Vec<_>>().join(","))
}

/// `cause` is what changes made here are written down with.
pub async fn run(app: &App, text: &str, params: Vec<Value>, cause: &str) -> Result<Value> {
    let text = text.trim().trim_end_matches(';');
    let params: Vec<Param> = params.into_iter().map(Param).collect();
    let mut client = app.sql.get().await?;
    let tx = client.transaction().await.map_err(problem)?;
    let limit = app.settings.statement_timeout.as_millis();
    tx.batch_execute(&format!("SET LOCAL statement_timeout = {limit}")).await.map_err(problem)?;
    tx.query("SELECT set_config('pb.context', $1, true)", &[&cause]).await.map_err(problem)?;
    let asked = tx.prepare(text).await.map_err(problem)?;
    if asked.params().len() != params.len() { return Err(Error::invalid(format!("The query has {} values in it and was sent {}.", asked.params().len(), params.len())).code("sql_error")); }
    let answer = if asked.columns().is_empty() {
        let refs: Vec<&(dyn ToSql + Sync)> = params.iter().map(|p| p as _).collect();
        json!({"rows": [], "count": tx.execute(&asked, &refs).await.map_err(problem)?})
    } else {
        // Postgres makes the JSON; what cannot stand inside another query is read value by value
        tx.batch_execute("SAVEPOINT whole").await.map_err(problem)?;
        let (query, whole) = match tx.prepare(&format!("WITH q AS (\n{text}\n) SELECT to_jsonb(q) FROM q")).await {
            Ok(query) => (query, true),
            Err(_) => { tx.batch_execute("ROLLBACK TO SAVEPOINT whole").await.map_err(problem)?; (asked, false) }
        };
        let rows = tx.query_raw(&query, params.iter().map(|p| p as &(dyn ToSql + Sync))).await.map_err(problem)?;
        let (mut rows, mut out, mut size) = (std::pin::pin!(rows), Vec::new(), 0);
        while let Some(row) = rows.try_next().await.map_err(problem)? {
            let row = if whole { row.try_get(0).map_err(problem)? } else { read(&row)? };
            size += row.to_string().len();
            if out.len() == MOST_ROWS || size > LARGEST { return Err(Error::invalid(format!("The answer is larger than {MOST_ROWS} rows or {} MB. Ask for less, with LIMIT.", LARGEST >> 20)).code("too_large")); }
            out.push(row);
        }
        json!({"count": out.len(), "rows": out})
    };
    tx.commit().await.map_err(problem)?;
    app.events.wake();
    Ok(answer)
}
fn read(row: &Row) -> Result<Value> {
    let mut out = Map::new();
    for (i, column) in row.columns().iter().enumerate() {
        macro_rules! get { ($ty:ty) => { row.try_get::<_, Option<$ty>>(i).map_err(problem)?.map_or(Value::Null, |v| json!(v)) } }
        let value = match *column.type_() {
            Type::BOOL => get!(bool), Type::INT2 => get!(i16), Type::INT4 => get!(i32), Type::INT8 => get!(i64), Type::FLOAT4 => get!(f32), Type::FLOAT8 => get!(f64),
            Type::TEXT | Type::VARCHAR | Type::BPCHAR | Type::NAME => get!(String), Type::JSON | Type::JSONB => get!(Value), Type::TEXT_ARRAY => get!(Vec<String>),
            Type::TIMESTAMPTZ => get!(chrono::DateTime<chrono::Utc>), Type::TIMESTAMP => get!(chrono::NaiveDateTime), Type::DATE => get!(chrono::NaiveDate),
            _ => return Err(Error::invalid(format!("Write {}::text: a {} cannot be read from this kind of query.", column.name(), column.type_())).code("sql_error")),
        };
        out.insert(column.name().into(), value);
    }
    Ok(Value::Object(out))
}
/// What Postgres says about someone's own SQL is for them to read.
fn problem(error: tokio_postgres::Error) -> Error {
    match error.as_db_error() {
        Some(db) if *db.code() == SqlState::QUERY_CANCELED => Error::new(http::StatusCode::GATEWAY_TIMEOUT, "too_slow", "The query took too long."),
        Some(db) => Error::invalid(db.message()).code("sql_error").details(json!({"code": db.code().code(), "hint": db.hint(), "detail": db.detail()})),
        None if error.is_closed() => Error::unavailable("The database closed the connection. Try again."),
        None => Error::invalid(error.to_string()).code("sql_error"),
    }
}
