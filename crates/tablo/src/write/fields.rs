//! Which fields a body may set.

use axum::http::StatusCode;
use kernel::{Error, Result, catalog::Table};
use serde_json::{Map, Value, json};

use crate::query::builder::QueryBuilder;

/// The fields a body may set, as it names them.
pub(crate) fn writable_fields<'a>(
    asking: &QueryBuilder,
    table: &'a Table,
    body: &Map<String, Value>,
    making: bool,
) -> Result<Vec<&'a str>> {
    let settings = &table.settings;
    let mut fields = Vec::new();
    let mut unknown = Vec::new();
    for name in body.keys() {
        match table.column(name) {
            Some(c) if c.generated => unknown.push(name.as_str()),
            Some(c) if asking.service => fields.push(c.name.as_str()),
            // who made a row is not up to them
            Some(c) if settings.owner_field.as_ref() == Some(&c.name) => {}
            Some(c)
                if settings.hidden.contains(&c.name)
                    || settings.readonly.contains(&c.name)
                    || (!making && table.primary_key.as_ref() == Some(&c.name)) =>
            {
                unknown.push(name.as_str())
            }
            Some(c) => fields.push(c.name.as_str()),
            None => unknown.push(name.as_str()),
        }
    }
    if !unknown.is_empty() {
        return Err(Error::new(
            StatusCode::UNPROCESSABLE_ENTITY,
            "validation_failed",
            format!(
                "{} has no field you can write called {}.",
                table.name,
                unknown
                    .iter()
                    .map(|n| format!("\"{n}\""))
                    .collect::<Vec<_>>()
                    .join(", ")
            ),
        )
        .details(json!({"fields": unknown})));
    }
    Ok(fields)
}

/// `updated_at` keeps itself, unless it was written.
pub(crate) fn touch_updated_at(table: &Table, fields: &[&str]) -> Option<String> {
    (table
        .column("updated_at")
        .is_some_and(|c| c.ty.starts_with("timestamp") && !c.generated)
        && !fields.contains(&"updated_at"))
    .then(|| "\"updated_at\" = now()".to_owned())
}

/// A body that must be one record.
pub fn one_record(value: Value) -> Result<Map<String, Value>> {
    match value {
        Value::Object(map) => Ok(map),
        _ => Err(Error::invalid("Send the record as a JSON object.")),
    }
}
