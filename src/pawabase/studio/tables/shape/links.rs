//! Columns that point at other tables, and the trigger that keeps `updated_at`.

use crate::engine::catalog::Catalog;
use crate::engine::policy::ident;
use serde_json::{Value, json};

use crate::studio::request::text;
use crate::studio::tables::shape::complete::field;
use crate::studio::tables::shape::rules::required;
use crate::studio::tables::shape::table_name;
use crate::studio::tables::shape::types::stored;

/// A column that points at another table of the project, when their types meet.
///
/// Gives the column and its foreign key. When the other row is deleted the column is emptied, or, when it must have a value, the other row cannot be deleted.
fn link(catalog: &Catalog, definition: &Value, relation: &Value) -> Option<(String, String)> {
    if relation["type"] != "belongs_to" {
        return None;
    }
    let (column, to) = (text(relation, "field"), text(relation, "resource"));
    let there = if to == text(definition, "name") {
        stored(&json!({"type": text(definition, "id_type")})).ok()?
    } else {
        let table = catalog.tables.get(to)?;
        table.column(table.primary_key.as_deref()?)?.ty.clone()
    };
    let key = if to == text(definition, "name") {
        text(definition, "primary_key").to_owned()
    } else {
        catalog.tables[to].primary_key.clone()?
    };
    let own = field(definition, column)?;
    if stored(own).ok()? != there {
        return None;
    }
    let then = if required(own) { "NO ACTION" } else { "SET NULL" };
    Some((
        column.into(),
        format!(
            "FOREIGN KEY ({}) REFERENCES {} ({}) ON DELETE {then}",
            ident(column),
            table_name(to),
            ident(&key)
        ),
    ))
}

/// What that constraint is called.
pub fn link_name(column: &str) -> String {
    ident(&format!("pb_link_{}", column.chars().take(50).collect::<String>()))
}
/// Every such column of a definition.
pub fn links(catalog: &Catalog, definition: &Value) -> Vec<(String, String)> {
    definition["relations"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|relation| link(catalog, definition, relation))
        .collect()
}

/// The trigger's name, the same on every table.
pub const TOUCH: &str = "pb_touch";

/// Makes the trigger that writes down when a row was changed.
pub fn touch(table: &str) -> String {
    format!(
        "CREATE OR REPLACE TRIGGER {TOUCH} BEFORE UPDATE ON {} FOR \
             EACH ROW EXECUTE FUNCTION studio.touch()",
        table_name(table)
    )
}
