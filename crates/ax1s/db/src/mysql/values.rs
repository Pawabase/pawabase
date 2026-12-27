//! Values on their way to and from MySQL.

use crate::{Record, Value};
use chrono::{Datelike, NaiveDate, Timelike};
use mysql_async::{Column, Row, Value as My, consts::ColumnType};
use std::sync::Arc;

/// What MySQL calls the character set of things that are not text.
const BINARY: u16 = 63;

pub fn names(columns: &[Column]) -> Arc<[String]> {
    columns.iter().map(|column| column.name_str().into_owned()).collect()
}

pub fn record(row: Row, names: &Arc<[String]>) -> Record {
    let columns = row.columns();
    let values = row.unwrap().into_iter().zip(columns.iter()).map(|(v, c)| read(v, c)).collect();
    Record::new(names.clone(), values)
}

fn read(value: My, column: &Column) -> Value {
    match value {
        My::NULL => Value::Null,
        My::Int(n) => Value::Int(n),
        My::UInt(n) => i64::try_from(n).map_or_else(|_| Value::Text(n.to_string()), Value::Int),
        My::Float(n) => Value::Float(n.into()),
        My::Double(n) => Value::Float(n),
        My::Bytes(bytes) => read_bytes(bytes, column),
        My::Date(year, month, day, hour, minute, second, micro) => {
            let date = NaiveDate::from_ymd_opt(year.into(), month.into(), day.into());
            match column.column_type() {
                // MySQL knows a day 0. It is not a date.
                _ if date.is_none() => Value::Null,
                ColumnType::MYSQL_TYPE_DATE => {
                    Value::Text(format!("{year:04}-{month:02}-{day:02}"))
                }
                _ => date
                    .and_then(|date| {
                        date.and_hms_micro_opt(hour.into(), minute.into(), second.into(), micro)
                    })
                    .map_or(Value::Null, |time| Value::Time(time.and_utc())),
            }
        }
        My::Time(negative, days, hours, minutes, seconds, micros) => {
            let (sign, hours) = (if negative { "-" } else { "" }, days * 24 + u32::from(hours));
            let mut text = format!("{sign}{hours:02}:{minutes:02}:{seconds:02}");
            if micros > 0 {
                text.push_str(&format!(".{micros:06}"));
            }
            Value::Text(text)
        }
    }
}

fn read_bytes(bytes: Vec<u8>, column: &Column) -> Value {
    use ColumnType::*;
    match column.column_type() {
        MYSQL_TYPE_JSON => serde_json::from_slice(&bytes).map_or(Value::Bytes(bytes), Value::Json),
        MYSQL_TYPE_DECIMAL | MYSQL_TYPE_NEWDECIMAL => text(bytes),
        _ if column.character_set() == BINARY => Value::Bytes(bytes),
        _ => text(bytes),
    }
}

fn text(bytes: Vec<u8>) -> Value {
    String::from_utf8(bytes).map_or_else(|error| Value::Bytes(error.into_bytes()), Value::Text)
}

pub fn write(value: Value) -> My {
    match value {
        Value::Null | Value::Wrong(_) => My::NULL,
        Value::Bool(b) => My::Int(b.into()),
        Value::Int(n) => My::Int(n),
        Value::Float(n) => My::Double(n),
        Value::Text(text) => My::Bytes(text.into_bytes()),
        Value::Bytes(bytes) => My::Bytes(bytes),
        Value::Json(json) => My::Bytes(json.to_string().into_bytes()),
        Value::Uuid(id) => My::Bytes(id.to_string().into_bytes()),
        array @ Value::Array(_) => My::Bytes(array.into_json().to_string().into_bytes()),
        // Every part fits: a month is at most 12.
        Value::Time(time) => My::Date(
            time.year().clamp(0, 9999) as u16,
            time.month() as u8,
            time.day() as u8,
            time.hour() as u8,
            time.minute() as u8,
            time.second() as u8,
            time.nanosecond() / 1000 % 1_000_000,
        ),
    }
}
