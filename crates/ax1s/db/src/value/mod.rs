//! What goes into a query and what comes out of it.

mod from;
mod to;

pub use from::FromValue;
pub use to::ToValue;

use chrono::{DateTime, Utc};
use uuid::Uuid;

/// A value on its way to or from a database.
#[derive(Debug, Clone, PartialEq)]
#[non_exhaustive]
pub enum Value {
    /// Nothing.
    Null,
    /// Yes or no. MySQL and SQLite keep it as 1 or 0.
    Bool(bool),
    /// A whole number.
    Int(i64),
    /// A number with a fraction.
    Float(f64),
    /// Text, and what is best written as text: exact decimals, dates, the values of an enum.
    Text(String),
    /// Bytes.
    Bytes(Vec<u8>),
    /// JSON. SQLite keeps it as text.
    Json(serde_json::Value),
    /// A moment. SQLite keeps it as text that sorts by time.
    Time(DateTime<Utc>),
    /// A UUID. MySQL and SQLite keep it as text.
    Uuid(Uuid),
    /// A Postgres array. MySQL and SQLite keep it as JSON.
    Array(Vec<Value>),
    /// Something that could not be written down. The query is refused, with this reason.
    #[doc(hidden)]
    Wrong(String),
}

impl Value {
    pub(crate) fn name(&self) -> &'static str {
        match self {
            Value::Null => "nothing",
            Value::Bool(_) => "a bool",
            Value::Int(_) => "a whole number",
            Value::Float(_) => "a number with a fraction",
            Value::Text(_) => "text",
            Value::Bytes(_) => "bytes",
            Value::Json(_) => "JSON",
            Value::Time(_) => "a time",
            Value::Uuid(_) => "a UUID",
            Value::Array(_) => "an array",
            Value::Wrong(_) => "a mistake",
        }
    }

    /// The value as JSON, for databases without arrays.
    #[cfg(any(feature = "mysql", feature = "sqlite"))]
    pub(crate) fn into_json(self) -> serde_json::Value {
        use serde_json::Value as Js;
        match self {
            Value::Null | Value::Wrong(_) => Js::Null,
            Value::Bool(b) => b.into(),
            Value::Int(n) => n.into(),
            Value::Float(n) => n.into(),
            Value::Text(text) => text.into(),
            Value::Bytes(bytes) => bytes.into(),
            Value::Json(json) => json,
            Value::Time(time) => time_text(time).into(),
            Value::Uuid(id) => id.to_string().into(),
            Value::Array(values) => values.into_iter().map(Value::into_json).collect(),
        }
    }

    fn from_json(json: serde_json::Value) -> Self {
        use serde_json::Value as Js;
        match json {
            Js::Null => Value::Null,
            Js::Bool(b) => Value::Bool(b),
            Js::Number(n) => match n.as_i64() {
                Some(n) => Value::Int(n),
                None => n.as_f64().map_or(Value::Null, Value::Float),
            },
            Js::String(text) => Value::Text(text),
            other => Value::Json(other),
        }
    }
}

/// Always the same length, so that it sorts by time as text.
pub(crate) fn time_text(time: DateTime<Utc>) -> String {
    time.format("%Y-%m-%dT%H:%M:%S%.6fZ").to_string()
}

/// Any type of yours, kept as JSON.
///
/// ```
/// use ax1s_db::{Json, sql};
/// let tags = vec!["new", "red"];
/// let query = sql!("insert into things (tags) values ({Json(&tags)})");
/// ```
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Json<T>(pub T);
