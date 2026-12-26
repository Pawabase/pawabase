//! How a field's values are written and compared, by its type in Postgres.

use chrono::NaiveDate;
use serde_json::{Value, json};

use super::values::time;

/// Whole numbers above this are no longer exact in a floating point number.
const EXACT: f64 = 9e15;

/// How a field's values compare.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Kind {
    Bool,
    Int,
    Number,
    Text,
    Uuid,
    Time,
    Date,
    Json,
    List(Box<Kind>),
    /// A type we know nothing about: compared as text, and it has no order.
    Other,
}

impl Kind {
    /// From the type's name as Postgres writes it (`format_type`).
    pub fn of(name: &str) -> Self {
        if let Some(inner) = name.strip_suffix("[]") {
            return Self::List(Box::new(Self::of(inner)));
        }
        // `numeric(10,2)` is a `numeric`
        match name.split('(').next().unwrap_or(name).trim() {
            "boolean" => Self::Bool,
            "smallint" | "integer" | "bigint" => Self::Int,
            "numeric" | "real" | "double precision" => Self::Number,
            "text" | "character varying" | "citext" => Self::Text,
            "uuid" => Self::Uuid,
            "date" => Self::Date,
            other if other.starts_with("timestamp") => Self::Time,
            "jsonb" => Self::Json,
            _ => Self::Other,
        }
    }

    /// What someone wrote in an address, as a value of this kind. `None` when it cannot be one.
    pub fn parse(&self, text: &str) -> Option<String> {
        match self {
            Self::Bool => matches!(text, "true" | "false").then(|| text.to_owned()),
            Self::Int => text.parse::<i64>().ok().map(|number| number.to_string()),
            Self::Uuid => {
                let lower = text.to_ascii_lowercase();
                is_uuid(&lower).then_some(lower)
            }
            Self::Text | Self::Other | Self::Json | Self::List(_) => {
                (!text.contains('\0')).then(|| text.to_owned())
            }
            _ => self.write(&json!(text), false),
        }
    }

    /// The value as this kind is written, or nothing when no field of this kind could ever hold it.
    ///
    /// `ordering` is for "more" and "less", where a number and its text are not the same thing.
    pub(super) fn write(&self, value: &Value, ordering: bool) -> Option<String> {
        let text = value.as_str();
        match self {
            Self::Bool => value.as_bool().map(|yes| yes.to_string()),
            Self::Int => {
                match value {
                    Value::Number(number) => number
                        .as_i64()
                        .map(|number| number.to_string())
                        .or_else(|| {
                            number
                                .as_f64()
                                .filter(|number| number.fract() == 0.0 && number.abs() < EXACT)
                                .map(|number| (number as i64).to_string())
                        }),
                    // `007` is another text than `7`, so it is no number here.
                    Value::String(text) if !ordering => text
                        .parse::<i64>()
                        .ok()
                        .map(|number| number.to_string())
                        .filter(|number| number == text),
                    _ => None,
                }
            }
            Self::Number => match value {
                Value::Number(number) => Some(number.to_string()),
                Value::String(text) if !ordering => text
                    .parse::<f64>()
                    .ok()
                    .filter(|number| number.is_finite())
                    .map(|_| text.clone()),
                _ => None,
            },
            Self::Text => match value {
                Value::String(text) => Some(text.clone()),
                Value::Number(number) if !ordering => Some(number.to_string()),
                _ => None,
            }
            .filter(|text| !text.contains('\0')),
            Self::Uuid => text.filter(|text| is_uuid(text)).map(str::to_owned),
            Self::Time => text.and_then(time).map(|time| time.to_rfc3339()),
            Self::Date => text
                .filter(|text| NaiveDate::parse_from_str(text, "%Y-%m-%d").is_ok())
                .map(str::to_owned),
            Self::Json => Some(value.to_string()),
            Self::List(_) | Self::Other => None,
        }
    }
}

/// As Postgres writes one: another way of writing it is another text everywhere else.
fn is_uuid(text: &str) -> bool {
    text.len() == 36
        && text.bytes().enumerate().all(|(index, byte)| {
            if matches!(index, 8 | 13 | 18 | 23) {
                byte == b'-'
            } else {
                matches!(byte, b'0'..=b'9' | b'a'..=b'f')
            }
        })
}
