//! Changing rows: one statement, which gives the row back or changes nothing. The policy is asked about the row as it was and as it would be, defaults and
//! triggers included; a row its writer may not have ends the statement (`pb.deny`).

use kernel::{Error, Result, catalog::{Operation, Table}, policy::{Where, ident}};
use serde_json::{Map, Value, json};
use crate::{ask::{Ask, Expand}, read::{Asking, key, missing}};

pub const MOST_AT_ONCE: usize = 1000;

/// The fields a body may set, as it names them.
fn allowed<'a>(asking: &Asking, table: &'a Table, body: &Map<String, Value>, making: bool) -> Result<Vec<&'a str>> {
    let settings = &table.settings;
    let mut fields = Vec::new();
    let mut unknown = Vec::new();
    for name in body.keys() {
        match table.column(name) {
            Some(c) if c.generated => unknown.push(name.as_str()),
            Some(c) if asking.service => fields.push(c.name.as_str()),
            // who made a row is not up to them
            Some(c) if settings.owner_field.as_ref() == Some(&c.name) => {}
            Some(c) if settings.hidden.contains(&c.name) || settings.readonly.contains(&c.name) || (!making && table.primary_key.as_ref() == Some(&c.name)) => unknown.push(name.as_str()),
            Some(c) => fields.push(c.name.as_str()),
            None => unknown.push(name.as_str()),
        }
    }
    if !unknown.is_empty() {
        return Err(Error::new(axum::http::StatusCode::UNPROCESSABLE_ENTITY, "validation_failed", format!("{} has no field you can write called {}.", table.name, unknown.iter().map(|n| format!("\"{n}\"")).collect::<Vec<_>>().join(", "))).details(json!({"fields": unknown})));
    }
    Ok(fields)
}
/// Who makes a change and why, for the event it becomes: ` pb AS (...)` and what joins it.
fn cause(asking: &mut Asking, table: &Table) -> Option<String> {
    table.settings.events.then(|| { let place = asking.params.text(asking.ctx.cause()); format!("WITH pb AS MATERIALIZED (SELECT set_config('pb.context', {place}, true))") })
}
/// The row, if its writer may have it.
fn given(asking: &mut Asking, table: &Table, rule: &Where, expand: &[Expand], select: Option<&[String]>) -> Result<String> {
    let row = asking.row(table, "t", select, expand)?;
    Ok(match rule { Where::All => format!("({row})::text"), Where::None => "pb.deny()::text".into(), Where::If(sql) => format!("CASE WHEN {sql} THEN ({row})::text ELSE pb.deny()::text END") })
}

/// The statement that makes rows; one text comes back for each. With `on_conflict`, a row that is there already is changed instead.
pub fn create(asking: &mut Asking, table: &Table, mut rows: Vec<Map<String, Value>>, ask: &Ask) -> Result<String> {
    if rows.len() > MOST_AT_ONCE { return Err(Error::invalid(format!("At most {MOST_AT_ONCE} records at once."))); }
    if let Some(owner) = table.settings.owner_field.as_ref().filter(|f| table.column(f).is_some()) && let Some(caller) = &asking.ctx.caller {
        for row in &mut rows { row.insert(owner.clone(), json!(caller.id)); }
    }
    let mut fields: Vec<&str> = Vec::new();
    for row in &rows { for name in allowed(asking, table, row, true)? { if !fields.contains(&name) { fields.push(name); } } }
    if let Some(owner) = &table.settings.owner_field && asking.ctx.caller.is_some() && let Some(c) = table.column(owner) && !fields.contains(&c.name.as_str()) { fields.push(&c.name); }
    // left out of one row but not another, a field would be null and not its default
    if rows.iter().any(|row| fields.iter().any(|f| !row.contains_key(*f) && table.column(f).is_some_and(|c| c.default.is_some()))) { return Err(Error::invalid("Every record in a list must have the same fields.")); }
    if let [row] = rows.as_slice() { asking.about["input"] = Value::Object(row.clone()); }
    let making = asking.allowed(table, Operation::Create, "t")?;
    if making == Where::None { return Err(asking.refused()); }
    let with = cause(asking, table);
    let name = ident(&table.name);
    let from = if fields.is_empty() {
        if rows.len() != 1 { return Err(Error::invalid("There is nothing in these records.")); }
        if with.is_some() { "SELECT FROM pb".to_owned() } else { "DEFAULT VALUES".to_owned() }
    } else {
        let place = asking.params.text(Value::Array(rows.into_iter().map(Value::Object).collect()).to_string());
        let list = |prefix: &str| fields.iter().map(|f| format!("{prefix}{}", ident(f))).collect::<Vec<_>>().join(", ");
        format!("({}) SELECT {} FROM jsonb_populate_recordset(null::public.{name}, ({place})::jsonb) r{}", list(""), list("r."), if with.is_some() { ", pb" } else { "" })
    };
    let mut rule = making;
    let mut conflict = String::new();
    if !ask.on_conflict.is_empty() {
        for f in &ask.on_conflict { if table.column(f).is_none() || !fields.contains(&f.as_str()) { return Err(Error::invalid(format!("\"{f}\" must be a field of every record to look for one that is there already."))); } }
        let changing = asking.allowed(table, Operation::Update, "t")?;
        let owner = table.settings.owner_field.as_deref().filter(|_| !asking.service);
        let set: Vec<String> = fields.iter().filter(|f| !ask.on_conflict.iter().any(|c| c == *f) && Some(**f) != owner).map(|f| format!("{0} = excluded.{0}", ident(f))).chain(touched(table, &fields)).collect();
        let on = ask.on_conflict.iter().map(|f| ident(f)).collect::<Vec<_>>().join(", ");
        conflict = match &changing {
            Where::None => return Err(asking.refused()),
            _ if set.is_empty() => format!(" ON CONFLICT ({on}) DO NOTHING"),
            // a row that is there but is not theirs ends the statement
            Where::All => format!(" ON CONFLICT ({on}) DO UPDATE SET {}", set.join(", ")),
            Where::If(sql) => format!(" ON CONFLICT ({on}) DO UPDATE SET {} WHERE CASE WHEN {sql} THEN true ELSE pb.deny() IS NULL END", set.join(", ")),
        };
        rule = both(rule, changing);
    }
    let row = given(asking, table, &rule, &ask.expand, ask.select.as_deref())?;
    Ok(format!("{} INSERT INTO public.{name} AS t {from}{conflict} RETURNING {row}", with.unwrap_or_default()))
}
fn both(a: Where, b: Where) -> Where {
    match (a, b) { (Where::None, _) | (_, Where::None) => Where::None, (Where::All, x) | (x, Where::All) => x, (Where::If(a), Where::If(b)) => Where::If(format!("({a} AND {b})")) }
}
/// `updated_at` keeps itself, unless it was written.
fn touched(table: &Table, fields: &[&str]) -> Option<String> { (table.column("updated_at").is_some_and(|c| c.ty.starts_with("timestamp") && !c.generated) && !fields.contains(&"updated_at")).then(|| "\"updated_at\" = now()".to_owned()) }

/// The statement that changes a row, or nothing when the body asks for no change. `whole` puts what is left out back to its default.
pub fn update(asking: &mut Asking, table: &Table, id: &str, body: Map<String, Value>, whole: bool, ask: &Ask) -> Result<Option<String>> {
    let fields = allowed(asking, table, &body, false)?;
    if fields.is_empty() && !whole { return Ok(None); }
    asking.about["input"] = Value::Object(body.clone());
    let rule = asking.allowed(table, Operation::Update, "t")?;
    let was = match &rule { Where::None => return Err(asking.refused()), Where::All => String::new(), Where::If(sql) => format!(" AND {sql}") };
    let key = key(asking, table, id)?;
    let with = cause(asking, table);
    let mut set: Vec<String> = fields.iter().map(|f| format!("{0} = r.{0}", ident(f))).collect();
    if whole {
        let kept = |name: &String| table.primary_key.as_ref() == Some(name) || table.settings.owner_field.as_ref() == Some(name) || table.settings.hidden.contains(name) || table.settings.readonly.contains(name) || name == "created_at" || name == "updated_at";
        set.extend(table.columns.iter().filter(|c| !c.generated && !fields.contains(&c.name.as_str()) && !kept(&c.name)).map(|c| format!("{} = DEFAULT", ident(&c.name))));
    }
    set.extend(touched(table, &fields));
    if set.is_empty() { return Ok(None); }
    let place = asking.params.text(Value::Object(body).to_string());
    let name = ident(&table.name);
    let row = given(asking, table, &rule, &ask.expand, ask.select.as_deref())?;
    Ok(Some(format!("{} UPDATE public.{name} AS t SET {} FROM jsonb_populate_record(null::public.{name}, ({place})::jsonb) r{} WHERE {key}{was} RETURNING {row}", with.as_deref().unwrap_or_default(), set.join(", "), if with.is_some() { ", pb" } else { "" })))
}
pub fn delete(asking: &mut Asking, table: &Table, id: &str) -> Result<String> {
    let rule = match asking.allowed(table, Operation::Delete, "t")? { Where::All => String::new(), Where::None => return Err(asking.refused()), Where::If(sql) => format!(" AND {sql}") };
    let key = key(asking, table, id)?;
    let with = cause(asking, table);
    Ok(format!("{} DELETE FROM public.{} AS t{} WHERE {key}{rule} RETURNING ''::text", with.as_deref().unwrap_or_default(), ident(&table.name), if with.is_some() { " USING pb" } else { "" }))
}
/// A body that must be one record.
pub fn record(value: Value) -> Result<Map<String, Value>> { match value { Value::Object(map) => Ok(map), _ => Err(Error::invalid("Send the record as a JSON object.")) } }
pub fn not_found<T>(found: Option<T>) -> Result<T> { found.ok_or_else(missing) }
