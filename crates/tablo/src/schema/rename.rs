//! The settings of a table after one of its fields got another name, or went.

use kernel::{
    App, Error, Result,
    app::Changed,
    catalog::{Rule, Table, TableSettings},
    policy::Cond,
};
use serde_json::{Value, json};

use crate::schema::{names::find_table, settings::store_settings};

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
            .filter_map(|f| {
                if f == old {
                    new.map(str::to_owned)
                } else {
                    Some(f.clone())
                }
            })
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
            rename_in_policy(p, old, new);
        }
        if Cond::read(p)?
            .fields(&app.catalog().policies)?
            .iter()
            .any(|f| f == old)
        {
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
    now.settings.search = if s.search.len() == table.settings.search.len() {
        s.search.clone()
    } else {
        vec![]
    };
    store_settings(app, &now, Some(s)).await
}

/// A field's name in a policy written on the table itself.
fn rename_in_policy(value: &mut Value, old: &str, new: &str) {
    match value {
        Value::String(s) if s == "owner" => {
            if old == "owner_id" {
                *value = json!({"owner": new});
            }
        }
        Value::String(s) => {
            if let Some(rest) = s.strip_prefix("$record.")
                && (rest == old || rest.starts_with(&format!("{old}.")))
            {
                *s = format!("$record.{new}{}", &rest[old.len()..]);
            }
        }
        Value::Array(list) => list.iter_mut().for_each(|v| rename_in_policy(v, old, new)),
        Value::Object(map) => {
            for (key, v) in map {
                match key.as_str() {
                    "owner" | "org" => {
                        let field = v.as_str().unwrap_or(if key == "owner" {
                            "owner_id"
                        } else {
                            "org_id"
                        });
                        if field == old {
                            *v = json!(new);
                        }
                    }
                    "all" | "any" | "not" => rename_in_policy(v, old, new),
                    // a value here may be the word "owner"
                    _ => match v {
                        Value::Array(sides) => {
                            for side in sides {
                                if side.as_str().is_some_and(|s| s.starts_with('$')) {
                                    rename_in_policy(side, old, new);
                                }
                            }
                        }
                        side => {
                            if side.as_str().is_some_and(|s| s.starts_with('$')) {
                                rename_in_policy(side, old, new);
                            }
                        }
                    },
                }
            }
        }
        _ => {}
    }
}
