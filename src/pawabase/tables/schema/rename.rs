//! The settings of a table after one of its fields got another name, or went.

use crate::engine::{
    App, Error, Result,
    app::Changed,
    catalog::{Renames, Rule, Table, TableSettings, rename_in_policy},
    policy::Cond,
};
use serde_json::json;

use crate::tables::schema::{names::find_table, settings::store_settings};

/// A table's settings after a field got another name, or went. Refused when a policy with a
/// name of its own looks at the old one.
pub fn settings_without(
    app: &App,
    table: &Table,
    old: &str,
    new: Option<&str>,
) -> Result<TableSettings> {
    let mut s = table.settings.clone();
    let swap = |list: &mut Vec<String>| {
        *list = list
            .iter()
            .filter_map(|f| if f == old { new.map(str::to_owned) } else { Some(f.clone()) })
            .collect()
    };
    swap(&mut s.search);
    swap(&mut s.hidden);
    swap(&mut s.readonly);
    if s.owner_field.as_deref() == Some(old) {
        s.owner_field = new.map(str::to_owned);
    }
    for (operation, rule) in &mut s.operations {
        let Rule::Policy(p) = rule else { continue };
        if let Some(new) = new {
            rename_in_policy(p, &Renames::from([(old.to_owned(), new.to_owned())]));
        }
        if Cond::read(p)?.fields(&app.catalog().policies)?.iter().any(|f| f == old) {
            return Err(Error::conflict(format!(
                "The policy for {} looks at \"{old}\". Change that first.",
                json!(operation).as_str().unwrap_or_default()
            ))
            .code("in_use"));
        }
    }
    Ok(s)
}

/// Stores what [`settings_without`] gave, once the field has changed.
pub async fn field_moved(app: &App, table: &Table, s: TableSettings) -> Result<()> {
    app.changed(Changed::Catalog).await?;
    if !table.exposed {
        return Ok(());
    }
    let mut now = find_table(&app.catalog(), &table.name)?.clone();
    // Postgres keeps the search index when a field is renamed, and drops it with the field
    now.settings.search =
        if s.search.len() == table.settings.search.len() { s.search.clone() } else { vec![] };
    store_settings(app, &now, Some(s)).await
}
