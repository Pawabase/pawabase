//! Values, names and types: how each is written in SQL.

use kernel::catalog::{Column, Table};
use kernel::policy::ident;
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::request::text;

/// The columns every table with timestamps has.
pub const TIMES: [&str; 2] = ["created_at", "updated_at"];

/// The types of fields that are kept as JSON.
const JSON: [&str; 4] = ["json", "array", "object", "ref"];

/// A value as SQL. For places Postgres takes no parameters in, such as a default; quotes are doubled, so a text cannot end early.
pub fn literal(value: &Value) -> String {
    match value {
        Value::Null => "NULL".into(),
        Value::Bool(b) => b.to_string(),
        Value::Number(n) => n.to_string(),
        Value::String(words) => format!("'{}'", words.replace('\'', "''").replace('\0', "")),
        other => format!("'{}'", other.to_string().replace('\'', "''")),
    }
}

/// A table's name with its schema, quoted.
pub fn table_name(name: &str) -> String {
    format!("public.{}", ident(name))
}
/// Whether something may be the name of a column or a schema.
pub fn check_name(name: &str) -> Result<()> {
    let fits = name.len() <= 63
        && name.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
        && name.chars().all(|c| c.is_ascii_alphanumeric() || c == '_');
    if fits {
        Ok(())
    } else {
        Err(Error::invalid(format!(
            "\"{name}\" cannot be a name: use letters, digits and _, and \
             start with a letter."
        ))
        .code("validation_failed"))
    }
}

/// A whole number of a field, also when it was sent as `10.0`.
pub fn whole(field: &Value, name: &str) -> Option<i64> {
    field[name]
        .as_i64()
        .or_else(|| field[name].as_f64().map(|n| n as i64))
}
/// How a field is stored: its type in Postgres.
pub fn stored(field: &Value) -> Result<String> {
    let kind = field["type"].as_str().unwrap_or("string");
    Ok(match kind {
        "string" => format!(
            "character varying({})",
            whole(field, "max_length")
                .filter(|n| (1..=10_000).contains(n))
                .unwrap_or(255)
        ),
        "email" => "character varying(320)".into(),
        "text" | "url" | "ulid" => "text".into(),
        "integer" => "bigint".into(),
        "number" => "double precision".into(),
        "boolean" => "boolean".into(),
        "datetime" => "timestamp with time zone".into(),
        "date" => "date".into(),
        "uuid" => "uuid".into(),
        "vector" => format!(
            "vector({})",
            whole(field, "dimensions")
                .filter(|n| (1..=16_000).contains(n))
                .ok_or_else(|| Error::invalid(format!(
                    "{}: say how many numbers a vector has.",
                    text(field, "name")
                )))?
        ),
        other if JSON.contains(&other) => "jsonb".into(),
        other => {
            return Err(Error::invalid(format!(
                "There is no type called \"{other}\"."
            )));
        }
    })
}

/// The field a column would be, for one made outside Studio.
pub fn read(c: &Column) -> Value {
    let ty = c.ty.as_str();
    let size = |start: &str| {
        ty.strip_prefix(start)
            .and_then(|r| r.strip_suffix(')'))
            .and_then(|n| n.parse::<i64>().ok())
    };
    let kind = match ty {
        "smallint" | "integer" | "bigint" => "integer",
        "real" | "double precision" => "number",
        "boolean" => "boolean",
        "date" => "date",
        "uuid" => "uuid",
        "json" | "jsonb" => "json",
        t if t.starts_with("numeric") => "number",
        t if t.starts_with("timestamp") => "datetime",
        t if t.starts_with("vector") => "vector",
        t if t.starts_with("character varying(") => "string",
        _ => "text",
    };
    let mut field = json!({"name": c.name, "type": kind});
    if let Some(n) = size("character varying(") {
        field["max_length"] = json!(n);
    }
    if let Some(n) = size("vector(") {
        field["dimensions"] = json!(n);
    }
    field
}

/// A default as a value, when it is one.
pub fn plain(default: &str) -> Option<Value> {
    if let Some((v, _)) = default.strip_prefix('\'').and_then(|t| t.rsplit_once('\'')) {
        return Some(if default.ends_with("jsonb") || default.ends_with("json") {
            serde_json::from_str(&v.replace("''", "'")).unwrap_or(json!(v))
        } else {
            json!(v.replace("''", "'"))
        });
    }
    serde_json::from_str::<Value>(default.trim_matches(['(', ')']))
        .ok()
        .filter(|v| v.is_number() || v.is_boolean())
}

/// Which kind of id a table has, by the type of its key.
pub fn id_type(table: &Table, key: &str) -> &'static str {
    match table.column(key).map(|c| c.ty.as_str()) {
        Some("uuid") => "uuid",
        Some("smallint" | "integer" | "bigint") => "integer",
        _ => "ulid",
    }
}
