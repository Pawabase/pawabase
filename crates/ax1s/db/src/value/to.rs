//! From Rust into a query.

use super::{Json, Value, time_text};
use ax1s_core::Id;
use chrono::{DateTime, FixedOffset, NaiveDate, NaiveDateTime, NaiveTime, Utc};
use serde::Serialize;
use std::{borrow::Cow, net::IpAddr, sync::Arc};
use uuid::Uuid;

/// What can be a value in a query. Implement it for types of your own.
///
/// ```
/// use ax1s_db::{ToValue, Value};
/// struct Email(String);
/// impl ToValue for Email {
///     fn to_value(&self) -> Value {
///         self.0.to_value()
///     }
/// }
/// ```
#[diagnostic::on_unimplemented(
    message = "`{Self}` cannot be a value in a query",
    note = "wrap it in `Json(…)` to keep it as JSON, use `list(…)` for `in (…)`, or implement `ToValue`"
)]
pub trait ToValue {
    /// The value to send.
    fn to_value(&self) -> Value;
}

macro_rules! to {
    ($($type:ty => |$it:ident| $value:expr;)*) => {$(
        impl ToValue for $type {
            fn to_value(&self) -> Value {
                let $it = self;
                $value
            }
        }
    )*};
}

to! {
    bool => |it| Value::Bool(*it);
    i8 => |it| Value::Int(i64::from(*it));
    i16 => |it| Value::Int(i64::from(*it));
    i32 => |it| Value::Int(i64::from(*it));
    i64 => |it| Value::Int(*it);
    u8 => |it| Value::Int(i64::from(*it));
    u16 => |it| Value::Int(i64::from(*it));
    u32 => |it| Value::Int(i64::from(*it));
    // Larger than any whole number of a database: sent as text, which it reads as a decimal.
    u64 => |it| i64::try_from(*it).map_or_else(|_| Value::Text(it.to_string()), Value::Int);
    usize => |it| (*it as u64).to_value();
    isize => |it| Value::Int(*it as i64);
    f32 => |it| Value::Float(f64::from(*it));
    f64 => |it| Value::Float(*it);
    str => |it| Value::Text(it.to_owned());
    String => |it| Value::Text(it.clone());
    char => |it| Value::Text(it.to_string());
    [u8] => |it| Value::Bytes(it.to_vec());
    Vec<u8> => |it| Value::Bytes(it.clone());
    bytes::Bytes => |it| Value::Bytes(it.to_vec());
    serde_json::Value => |it| Value::Json(it.clone());
    DateTime<Utc> => |it| Value::Time(*it);
    DateTime<FixedOffset> => |it| Value::Time(it.with_timezone(&Utc));
    NaiveDateTime => |it| Value::Time(it.and_utc());
    NaiveDate => |it| Value::Text(it.to_string());
    NaiveTime => |it| Value::Text(it.to_string());
    Uuid => |it| Value::Uuid(*it);
    Id => |it| Value::Text(it.to_string());
    IpAddr => |it| Value::Text(it.to_string());
    Value => |it| it.clone();
}

impl<const N: usize> ToValue for [u8; N] {
    fn to_value(&self) -> Value {
        Value::Bytes(self.to_vec())
    }
}

impl<T: ToValue> ToValue for Option<T> {
    fn to_value(&self) -> Value {
        self.as_ref().map_or(Value::Null, T::to_value)
    }
}

impl<T: ToValue + ?Sized> ToValue for &T {
    fn to_value(&self) -> Value {
        (**self).to_value()
    }
}

impl<T: ToValue + ?Sized> ToValue for Box<T> {
    fn to_value(&self) -> Value {
        (**self).to_value()
    }
}

impl<T: ToValue + ?Sized> ToValue for Arc<T> {
    fn to_value(&self) -> Value {
        (**self).to_value()
    }
}

impl<T: ToValue + ToOwned + ?Sized> ToValue for Cow<'_, T> {
    fn to_value(&self) -> Value {
        (**self).to_value()
    }
}

impl<T: Serialize> ToValue for Json<T> {
    fn to_value(&self) -> Value {
        match serde_json::to_value(&self.0) {
            Ok(json) => Value::Json(json),
            Err(error) => Value::Wrong(format!("A value cannot be written as JSON: {error}")),
        }
    }
}

macro_rules! arrays {
    ($($type:ty)*) => {$(
        impl ToValue for Vec<$type> {
            fn to_value(&self) -> Value {
                self.as_slice().to_value()
            }
        }
        impl ToValue for [$type] {
            fn to_value(&self) -> Value {
                Value::Array(self.iter().map(ToValue::to_value).collect())
            }
        }
    )*};
}

arrays!(
    bool i16 i32 i64 f32 f64 String &String &str Uuid Id DateTime<Utc> serde_json::Value &serde_json::Value
    Option<bool> Option<i32> Option<i64> Option<f64> Option<String> Option<&str> Option<&String>
    Option<DateTime<Utc>> Option<serde_json::Value> Option<&serde_json::Value>
);

impl Value {
    /// As the text a database reads it from.
    pub(crate) fn into_text(self) -> String {
        match self {
            Value::Null | Value::Wrong(_) => String::new(),
            Value::Bool(b) => b.to_string(),
            Value::Int(n) => n.to_string(),
            Value::Float(n) => n.to_string(),
            Value::Text(text) => text,
            Value::Bytes(bytes) => String::from_utf8_lossy(&bytes).into_owned(),
            Value::Json(json) => json.to_string(),
            Value::Time(time) => time_text(time),
            Value::Uuid(id) => id.to_string(),
            Value::Array(values) => array_text(values),
        }
    }
}

/// `{"a","b",null}`, the way Postgres writes an array.
fn array_text(values: Vec<Value>) -> String {
    let mut text = String::from("{");
    for (i, value) in values.into_iter().enumerate() {
        if i > 0 {
            text.push(',');
        }
        match value {
            Value::Null => text.push_str("null"),
            Value::Array(inner) => text.push_str(&array_text(inner)),
            other => {
                text.push('"');
                for c in other.into_text().chars() {
                    if matches!(c, '"' | '\\') {
                        text.push('\\');
                    }
                    text.push(c);
                }
                text.push('"');
            }
        }
    }
    text.push('}');
    text
}
