//! From a database into Rust.

use super::{Json, Value};
use ax1s_core::Id;
use chrono::{DateTime, NaiveDate, NaiveDateTime, NaiveTime, Utc};
use serde::de::DeserializeOwned;
use uuid::Uuid;

/// What a column can be read as. Implement it for types of your own.
///
/// ```
/// use ax1s_db::{FromValue, Value};
/// struct Email(String);
/// impl FromValue for Email {
///     fn from_value(value: Value) -> Option<Self> {
///         String::from_value(value).map(Email)
///     }
/// }
/// ```
#[diagnostic::on_unimplemented(
    message = "a column cannot be read as `{Self}`",
    note = "mark the field `#[col(json)]` if it is kept as JSON, or implement `FromValue`"
)]
pub trait FromValue: Sized {
    /// `None` when the value does not fit. The error then names the column.
    fn from_value(value: Value) -> Option<Self>;
}

macro_rules! whole {
    ($($type:ty)*) => {$(
        impl FromValue for $type {
            fn from_value(value: Value) -> Option<Self> {
                match value {
                    Value::Int(n) => n.try_into().ok(),
                    // Sums come back as decimals, which are text here.
                    Value::Text(text) => text.parse().ok(),
                    _ => None,
                }
            }
        }
    )*};
}

whole!(i8 i16 i32 i64 u8 u16 u32 u64 usize isize);

impl FromValue for bool {
    fn from_value(value: Value) -> Option<Self> {
        match value {
            Value::Bool(b) => Some(b),
            Value::Int(n @ (0 | 1)) => Some(n == 1),
            _ => None,
        }
    }
}

impl FromValue for f64 {
    fn from_value(value: Value) -> Option<Self> {
        match value {
            Value::Float(n) => Some(n),
            Value::Int(n) => Some(n as f64),
            Value::Text(text) => text.parse().ok(),
            _ => None,
        }
    }
}

impl FromValue for f32 {
    fn from_value(value: Value) -> Option<Self> {
        f64::from_value(value).map(|n| n as f32)
    }
}

impl FromValue for String {
    fn from_value(value: Value) -> Option<Self> {
        match value {
            Value::Text(text) => Some(text),
            Value::Uuid(id) => Some(id.to_string()),
            Value::Json(json) => Some(json.to_string()),
            _ => None,
        }
    }
}

impl FromValue for Vec<u8> {
    fn from_value(value: Value) -> Option<Self> {
        match value {
            Value::Bytes(bytes) => Some(bytes),
            Value::Text(text) => Some(text.into_bytes()),
            _ => None,
        }
    }
}

impl FromValue for bytes::Bytes {
    fn from_value(value: Value) -> Option<Self> {
        Vec::from_value(value).map(Into::into)
    }
}

impl FromValue for serde_json::Value {
    fn from_value(value: Value) -> Option<Self> {
        match value {
            Value::Json(json) => Some(json),
            Value::Text(text) => serde_json::from_str(&text).ok(),
            Value::Bytes(bytes) => serde_json::from_slice(&bytes).ok(),
            _ => None,
        }
    }
}

impl<T: DeserializeOwned> FromValue for Json<T> {
    fn from_value(value: Value) -> Option<Self> {
        match value {
            Value::Json(json) => serde_json::from_value(json).ok(),
            Value::Text(text) => serde_json::from_str(&text).ok(),
            Value::Bytes(bytes) => serde_json::from_slice(&bytes).ok(),
            _ => None,
        }
        .map(Json)
    }
}

impl FromValue for DateTime<Utc> {
    fn from_value(value: Value) -> Option<Self> {
        match value {
            Value::Time(time) => Some(time),
            Value::Text(text) => read_time(&text),
            _ => None,
        }
    }
}

fn read_time(text: &str) -> Option<DateTime<Utc>> {
    if let Ok(time) = DateTime::parse_from_rfc3339(text) {
        return Some(time.with_timezone(&Utc));
    }
    // What `current_timestamp` gives in SQLite: UTC, without saying so.
    NaiveDateTime::parse_from_str(text, "%Y-%m-%d %H:%M:%S%.f").ok().map(|time| time.and_utc())
}

impl FromValue for NaiveDateTime {
    fn from_value(value: Value) -> Option<Self> {
        DateTime::from_value(value).map(|time| time.naive_utc())
    }
}

impl FromValue for NaiveDate {
    fn from_value(value: Value) -> Option<Self> {
        match value {
            Value::Text(text) => text.parse().ok(),
            Value::Time(time) => Some(time.date_naive()),
            _ => None,
        }
    }
}

impl FromValue for NaiveTime {
    fn from_value(value: Value) -> Option<Self> {
        String::from_value(value)?.parse().ok()
    }
}

impl FromValue for Uuid {
    fn from_value(value: Value) -> Option<Self> {
        match value {
            Value::Uuid(id) => Some(id),
            Value::Text(text) => text.parse().ok(),
            Value::Bytes(bytes) => Uuid::from_slice(&bytes).ok(),
            _ => None,
        }
    }
}

impl FromValue for Id {
    fn from_value(value: Value) -> Option<Self> {
        String::from_value(value)?.parse().ok()
    }
}

impl FromValue for Value {
    fn from_value(value: Value) -> Option<Self> {
        Some(value)
    }
}

impl<T: FromValue> FromValue for Option<T> {
    fn from_value(value: Value) -> Option<Self> {
        match value {
            Value::Null => Some(None),
            value => T::from_value(value).map(Some),
        }
    }
}

macro_rules! arrays {
    ($($type:ty)*) => {$(
        impl FromValue for Vec<$type> {
            fn from_value(value: Value) -> Option<Self> {
                items(value)?.into_iter().map(FromValue::from_value).collect()
            }
        }
    )*};
}

arrays!(bool i16 i32 i64 f32 f64 String Option<String> Uuid Id DateTime<Utc>);

fn items(value: Value) -> Option<Vec<Value>> {
    if let Value::Array(values) = value {
        return Some(values);
    }
    match serde_json::Value::from_value(value)? {
        serde_json::Value::Array(items) => Some(items.into_iter().map(Value::from_json).collect()),
        _ => None,
    }
}
