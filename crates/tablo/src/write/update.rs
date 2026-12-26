//! The statement that changes a row.

use kernel::{
    Result,
    catalog::{Operation, Table},
    policy::{Where, ident},
};
use serde_json::{Map, Value};

use crate::{
    query::{address::RowQuery, builder::QueryBuilder, one::key_condition},
    write::{
        fields::{touch_updated_at, writable_fields},
        returning::{change_cause, returned_row},
    },
};

/// The statement that changes a row, or nothing when the body asks for no change. `whole` puts
/// what is left out back to its default.
pub fn update_row(
    asking: &mut QueryBuilder,
    table: &Table,
    id: &str,
    body: Map<String, Value>,
    whole: bool,
    ask: &RowQuery,
) -> Result<Option<String>> {
    let fields = writable_fields(asking, table, &body, false)?;
    if fields.is_empty() && !whole {
        return Ok(None);
    }
    asking.about["input"] = Value::Object(body.clone());
    let rule = asking.allowed(table, Operation::Update, "t")?;
    let was = match &rule {
        Where::None => return Err(asking.refused()),
        Where::All => String::new(),
        Where::If(sql) => format!(" AND {sql}"),
    };
    let key = key_condition(asking, table, id)?;
    let with = change_cause(asking, table);
    let mut set: Vec<String> = fields
        .iter()
        .map(|f| format!("{0} = r.{0}", ident(f)))
        .collect();
    if whole {
        let kept = |name: &String| {
            table.primary_key.as_ref() == Some(name)
                || table.settings.owner_field.as_ref() == Some(name)
                || table.settings.hidden.contains(name)
                || table.settings.readonly.contains(name)
                || name == "created_at"
                || name == "updated_at"
        };
        set.extend(
            table
                .columns
                .iter()
                .filter(|c| !c.generated && !fields.contains(&c.name.as_str()) && !kept(&c.name))
                .map(|c| format!("{} = DEFAULT", ident(&c.name))),
        );
    }
    set.extend(touch_updated_at(table, &fields));
    if set.is_empty() {
        return Ok(None);
    }
    let place = asking.params.text(Value::Object(body).to_string());
    let name = ident(&table.name);
    let row = returned_row(asking, table, &rule, &ask.expand, ask.select.as_deref())?;
    Ok(Some(format!(
        "{} UPDATE public.{name} AS t SET {} FROM \
         jsonb_populate_record(null::public.{name}, ({place})::jsonb) r{} \
         WHERE {key}{was} RETURNING {row}",
        with.as_deref().unwrap_or_default(),
        set.join(", "),
        if with.is_some() { ", pb" } else { "" }
    )))
}
