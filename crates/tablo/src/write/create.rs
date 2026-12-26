//! The statement that makes rows.

use kernel::{
    Error, Result,
    catalog::{Operation, Table},
    policy::{Where, ident},
};
use serde_json::{Map, Value, json};

use crate::{
    query::{address::RowQuery, builder::QueryBuilder},
    write::{
        fields::{touch_updated_at, writable_fields},
        returning::{change_cause, returned_row},
    },
};

/// Rows in one request.
pub const MOST_AT_ONCE: usize = 1000;

/// The statement that makes rows; one text comes back for each. With `on_conflict`, a row that
/// is there already is changed instead.
pub fn insert_rows(
    asking: &mut QueryBuilder,
    table: &Table,
    mut rows: Vec<Map<String, Value>>,
    ask: &RowQuery,
) -> Result<String> {
    if rows.len() > MOST_AT_ONCE {
        return Err(Error::invalid(format!(
            "At most {MOST_AT_ONCE} records at once."
        )));
    }
    if let Some(owner) = table
        .settings
        .owner_field
        .as_ref()
        .filter(|f| table.column(f).is_some())
        && let Some(caller) = &asking.ctx.caller
    {
        for row in &mut rows {
            row.insert(owner.clone(), json!(caller.id));
        }
    }
    let mut fields: Vec<&str> = Vec::new();
    for row in &rows {
        for name in writable_fields(asking, table, row, true)? {
            if !fields.contains(&name) {
                fields.push(name);
            }
        }
    }
    if let Some(owner) = &table.settings.owner_field
        && asking.ctx.caller.is_some()
        && let Some(c) = table.column(owner)
        && !fields.contains(&c.name.as_str())
    {
        fields.push(&c.name);
    }
    // left out of one row but not another, a field would be null and not its default
    if rows.iter().any(|row| {
        fields
            .iter()
            .any(|f| !row.contains_key(*f) && table.column(f).is_some_and(|c| c.default.is_some()))
    }) {
        return Err(Error::invalid(
            "Every record in a list must have the same fields.",
        ));
    }
    if let [row] = rows.as_slice() {
        asking.about["input"] = Value::Object(row.clone());
    }
    let making = asking.allowed(table, Operation::Create, "t")?;
    if making == Where::None {
        return Err(asking.refused());
    }
    let with = change_cause(asking, table);
    let name = ident(&table.name);
    let from = if fields.is_empty() {
        if rows.len() != 1 {
            return Err(Error::invalid("There is nothing in these records."));
        }
        if with.is_some() {
            "SELECT FROM pb".to_owned()
        } else {
            "DEFAULT VALUES".to_owned()
        }
    } else {
        let place = asking
            .params
            .text(Value::Array(rows.into_iter().map(Value::Object).collect()).to_string());
        let list = |prefix: &str| {
            fields
                .iter()
                .map(|f| format!("{prefix}{}", ident(f)))
                .collect::<Vec<_>>()
                .join(", ")
        };
        format!(
            "({}) SELECT {} FROM jsonb_populate_recordset(null::public.{name}, \
             ({place})::jsonb) r{}",
            list(""),
            list("r."),
            if with.is_some() { ", pb" } else { "" }
        )
    };
    let mut rule = making;
    let mut conflict = String::new();
    if !ask.on_conflict.is_empty() {
        for f in &ask.on_conflict {
            if table.column(f).is_none() || !fields.contains(&f.as_str()) {
                return Err(Error::invalid(format!(
                    "\"{f}\" must be a field of every record to look for one that is \
                     there already."
                )));
            }
        }
        let changing = asking.allowed(table, Operation::Update, "t")?;
        let owner = table
            .settings
            .owner_field
            .as_deref()
            .filter(|_| !asking.service);
        let set: Vec<String> = fields
            .iter()
            .filter(|f| !ask.on_conflict.iter().any(|c| c == *f) && Some(**f) != owner)
            .map(|f| format!("{0} = excluded.{0}", ident(f)))
            .chain(touch_updated_at(table, &fields))
            .collect();
        let on = ask
            .on_conflict
            .iter()
            .map(|f| ident(f))
            .collect::<Vec<_>>()
            .join(", ");
        conflict = match &changing {
            Where::None => return Err(asking.refused()),
            _ if set.is_empty() => format!(" ON CONFLICT ({on}) DO NOTHING"),
            // a row that is there but is not theirs ends the statement
            Where::All => format!(" ON CONFLICT ({on}) DO UPDATE SET {}", set.join(", ")),
            Where::If(sql) => format!(
                " ON CONFLICT ({on}) DO UPDATE SET {} WHERE CASE WHEN {sql} THEN \
                 true ELSE pb.deny() IS NULL END",
                set.join(", ")
            ),
        };
        rule = both_rules(rule, changing);
    }
    let row = returned_row(asking, table, &rule, &ask.expand, ask.select.as_deref())?;
    Ok(format!(
        "{} INSERT INTO public.{name} AS t {from}{conflict} RETURNING {row}",
        with.unwrap_or_default()
    ))
}

/// Both rules together: a row that may be made or changed has to satisfy each.
fn both_rules(a: Where, b: Where) -> Where {
    match (a, b) {
        (Where::None, _) | (_, Where::None) => Where::None,
        (Where::All, x) | (x, Where::All) => x,
        (Where::If(a), Where::If(b)) => Where::If(format!("({a} AND {b})")),
    }
}
