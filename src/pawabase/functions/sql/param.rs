//! The values of a query.

use ax1s_db::postgres::tokio_postgres::types::{Format, IsNull, Kind, ToSql, Type, to_sql_checked};
use bytes::BytesMut;
use serde_json::Value;

/// A value as text, whatever the query wants it as: Postgres reads it.
#[derive(Debug)]
pub struct Param(pub Value);

impl ToSql for Param {
    fn to_sql(
        &self,
        ty: &Type,
        out: &mut BytesMut,
    ) -> std::result::Result<IsNull, Box<dyn std::error::Error + Sync + Send>> {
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
    fn accepts(_: &Type) -> bool {
        true
    }
    fn encode_format(&self, _: &Type) -> Format {
        Format::Text
    }
    to_sql_checked!();
}

/// A list the way Postgres writes an array: `{"a","b",NULL}`.
fn array(list: &[Value]) -> String {
    let one = |value: &Value| match value {
        Value::Null => "NULL".into(),
        Value::Array(inner) => array(inner),
        other => format!(
            "\"{}\"",
            other
                .as_str()
                .map_or_else(|| other.to_string(), str::to_owned)
                .replace('\\', "\\\\")
                .replace('"', "\\\"")
        ),
    };
    format!("{{{}}}", list.iter().map(one).collect::<Vec<_>>().join(","))
}
