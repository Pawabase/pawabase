//! What the data API looks like, for tools (OpenAPI) and for TypeScript.
//!
//! Both are made from the catalog when they are asked for, so they are never behind the tables.
//! Fields a table hides are in neither.

pub mod openapi;
pub mod typescript;

use kernel::{
    App,
    catalog::{Column, Table},
};

/// The tables that are in the API, by name.
pub(crate) fn served(app: &App) -> Vec<Table> {
    let mut all: Vec<Table> = app
        .catalog()
        .tables
        .values()
        .filter(|t| t.exposed)
        .cloned()
        .collect();
    all.sort_by(|a, b| a.name.cmp(&b.name));
    all
}

/// Whether an app can write this field.
pub(crate) fn writable(t: &Table, c: &Column) -> bool {
    !c.generated
        && !t.settings.readonly.contains(&c.name)
        && !t.settings.hidden.contains(&c.name)
        && t.settings.owner_field.as_ref() != Some(&c.name)
}
