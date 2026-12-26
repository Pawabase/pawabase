//! Tables somebody made outside Studio, and how each would be described, so that it can be taken in.

use kernel::Result;
use kernel::catalog::Table;
use serde_json::{Value, json};

use crate::client::Studio;
use crate::tables::shape;

/// Every table of the project that is not served. Without a primary key of one column there is no address for its rows, and that is said.
pub async fn outside(studio: &Studio) -> Result<Value> {
    let catalog = studio.app.catalog();
    let mut all: Vec<&Table> = catalog
        .tables
        .values()
        .filter(|table| !table.exposed)
        .collect();
    all.sort_by(|a, b| a.name.cmp(&b.name));
    Ok(json!({"data": all.into_iter().map(describe).collect::<Vec<_>>()}))
}

/// One of them, with the definition it would have.
fn describe(table: &Table) -> Value {
    let whole = shape::define(table, None);
    let definition = table.primary_key.as_ref().map(|key| {
        json!({
            "primary_key": key,
            "id_type": whole["id_type"],
            "timestamps": whole["timestamps"],
            "fields_": whole["fields"]
        })
    });
    let kind = |name: &str| {
        shape::fields(&whole)
            .iter()
            .find(|field| field["name"] == name)
            .map_or(json!("id"), |field| field["type"].clone())
    };
    let columns: Vec<Value> = table
        .columns
        .iter()
        .map(|column| {
            json!({
                "name": column.name,
                "type": column.ty,
                "field_type": kind(&column.name),
                "nullable": column.nullable
            })
        })
        .collect();
    let problem = if definition.is_none() {
        json!("It has no primary key of one column, so its rows cannot be told apart.")
    } else {
        Value::Null
    };
    json!({
        "table": table.name,
        "rows": table.rows,
        "columns": columns,
        "problem": problem,
        "definition": definition,
        "skipped": []
    })
}
