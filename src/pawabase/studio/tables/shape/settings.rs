//! What the data API is told about a table.

use crate::engine::Result;
use crate::engine::catalog::{Operation, Table};
use serde_json::{Map, Value, json};

use crate::studio::policies::translate;
use crate::studio::tables::shape::fields;

/// The settings the data API needs for a definition: who may do what, whose a row is, what can be searched, and what is hidden or cannot be written.
///
/// An operation that is off is `false`, which nobody may do. Only text columns can be searched, so others are left out.
pub fn settings(definition: &Value, catalog: &Table) -> Result<Value> {
    let owner = definition["owner_field"].as_str();
    let mut operations = Map::new();
    for op in Operation::ALL {
        let name = json!(op).as_str().unwrap_or_default().to_owned();
        let operation = &definition["operations"][&name];
        operations.insert(
            name,
            if operation["enabled"] == true {
                translate(&operation["policy"], owner)?
            } else {
                json!(false)
            },
        );
    }
    let textual = |n: &str| {
        catalog.column(n).is_some_and(|c| c.ty == "text" || c.ty.starts_with("character varying"))
    };
    let search: Vec<&str> = definition["operations"]["list"]["search"]["fields"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
        .filter(|n| textual(n))
        .collect();
    let with = |flag: &str| {
        fields(definition)
            .iter()
            .filter(|field| field[flag] == true)
            .map(|field| field["name"].clone())
            .collect::<Vec<_>>()
    };
    Ok(json!({
        "operations": operations,
        "owner_field": owner,
        "events": definition["events"] == true || definition["realtime"] == true,
        "search": search,
        "hidden": with("write_only"),
        "readonly": with("read_only")
    }))
}
