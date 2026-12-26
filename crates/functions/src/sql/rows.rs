//! Reading a row value by value, for statements Postgres cannot turn into JSON itself.

use kernel::{Error, Result};
use serde_json::{Map, Value, json};
use tokio_postgres::Row;
use tokio_postgres::types::Type;

use crate::sql::problem;

/// One row as JSON.
pub fn read_row(row: &Row) -> Result<Value> {
    let mut out = Map::new();
    for (i, column) in row.columns().iter().enumerate() {
        macro_rules! get {
            ($ty:ty) => {
                row.try_get::<_, Option<$ty>>(i)
                    .map_err(problem)?
                    .map_or(Value::Null, |v| json!(v))
            };
        }
        let value = match *column.type_() {
            Type::BOOL => get!(bool),
            Type::INT2 => get!(i16),
            Type::INT4 => get!(i32),
            Type::INT8 => get!(i64),
            Type::FLOAT4 => get!(f32),
            Type::FLOAT8 => get!(f64),
            Type::TEXT | Type::VARCHAR | Type::BPCHAR | Type::NAME => get!(String),
            Type::JSON | Type::JSONB => get!(Value),
            Type::TEXT_ARRAY => get!(Vec<String>),
            Type::TIMESTAMPTZ => get!(chrono::DateTime<chrono::Utc>),
            Type::TIMESTAMP => get!(chrono::NaiveDateTime),
            Type::DATE => get!(chrono::NaiveDate),
            _ => {
                return Err(Error::invalid(format!(
                    "Write {}::text: a {} cannot be read from this kind of query.",
                    column.name(),
                    column.type_()
                ))
                .code("sql_error"));
            }
        };
        out.insert(column.name().into(), value);
    }
    Ok(Value::Object(out))
}
