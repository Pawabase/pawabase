use std::{collections::HashMap, sync::Arc};
use axum::{Json, extract::{Path, Query, State}, http::StatusCode};
use kernel::{Admin, App, Error, Result, app::{Changed, audit}, catalog::{Rule, Table, TableSettings}, policy::{Cond, ident}};
use serde::Deserialize;
use serde_json::{Value, json};
use super::{alter, columns::{self, NewColumn}, found, name};

pub async fn list(State(app): State<Arc<App>>, _: Admin, Query(query): Query<HashMap<String, String>>) -> Json<Value> {
    let catalog = app.catalog();
    let q = query.get("q").map(|q| q.to_lowercase());
    let mut all: Vec<&Table> = catalog.tables.values().filter(|t| q.as_ref().is_none_or(|q| t.name.contains(q.as_str()))).filter(|t| query.get("exposed").is_none_or(|e| (e == "true") == t.exposed)).collect();
    all.sort_by(|a, b| a.name.cmp(&b.name));
    let number = |name: &str, or: usize| query.get(name).and_then(|v| v.parse::<usize>().ok()).unwrap_or(or).max(1);
    let (page, per_page) = (number("page", 1), number("per_page", 200).min(200));
    Json(json!({"data": all.iter().skip((page - 1).saturating_mul(per_page)).take(per_page).collect::<Vec<_>>(), "page": page, "per_page": per_page, "total": all.len()}))
}
pub async fn one(State(app): State<Arc<App>>, _: Admin, Path(table): Path<String>) -> Result<Json<Table>> { Ok(Json(found(&app.catalog(), &table)?.clone())) }

#[derive(Deserialize)]
pub struct New { name: String, #[serde(default)] columns: Vec<NewColumn>, #[serde(default)] settings: Option<Value> }
pub async fn create(State(app): State<Arc<App>>, ctx: Admin, Json(mut body): Json<New>) -> Result<(StatusCode, Json<Table>)> {
    let table = name(&body.name)?.to_owned();
    let catalog = app.catalog();
    if catalog.tables.contains_key(&table) { return Err(Error::conflict(format!("There is a table called \"{table}\" already.")).code("already_exists")); }
    if table == "batch" || table == "manage" { return Err(Error::invalid(format!("\"{table}\" is an address of ours. Choose another name."))); }
    if !body.columns.iter().any(|c| c.primary) {
        // a field called id is the key; without one, there is one
        match body.columns.iter_mut().find(|c| c.name == "id") { Some(id) => id.primary = true, None => body.columns.insert(0, serde_json::from_value(json!({"name": "id", "type": "uuid", "primary": true})).map_err(Error::internal)?) }
    }
    let mut parts = Vec::new();
    for c in &body.columns { parts.push(columns::sql(&catalog, c, Some(&table))?); }
    let mut all = vec![format!("CREATE TABLE public.{} ({})", ident(&table), parts.join(", "))];
    all.extend(body.columns.iter().filter_map(|c| columns::link_index(&table, c)));
    let given = body.settings.map(settings).transpose()?.unwrap_or_default();
    alter(&app, None, &all).await?;
    app.changed(Changed::Catalog).await?;
    if let Err(error) = keep(&app, found(&app.catalog(), &table)?, Some(given)).await {
        // the settings do not fit the table: neither is made
        alter(&app, None, &[format!("DROP TABLE public.{}", ident(&table))]).await?;
        app.changed(Changed::Catalog).await?;
        return Err(error);
    }
    app.changed(Changed::Catalog).await?;
    audit(&app.db().await?, &ctx, "table.created", &table, json!({})).await?;
    Ok((StatusCode::CREATED, Json(found(&app.catalog(), &table)?.clone())))
}
fn settings(value: Value) -> Result<TableSettings> { serde_json::from_value(value).map_err(|e| Error::invalid(format!("The settings cannot be read: {e}."))) }
/// Refuses settings that name what is not there.
fn fits(app: &App, table: &Table, s: &TableSettings) -> Result<()> {
    let policies = &app.catalog().policies;
    for f in s.owner_field.iter().chain(&s.search).chain(&s.hidden).chain(&s.readonly) { if table.column(f).is_none() { return Err(Error::invalid(format!("{} has no field called \"{f}\".", table.name)).code("unknown_field")); } }
    for f in &s.search { if table.column(f).is_some_and(|c| c.ty != "text" && !c.ty.starts_with("character varying")) { return Err(Error::invalid(format!("\"{f}\" is not text, so it cannot be searched in."))); } }
    for (operation, rule) in &s.operations {
        let Rule::Policy(p) = rule else { continue };
        let cond = Cond::read(p)?;
        for f in cond.fields(policies)? { if table.column(&f).is_none() { return Err(Error::invalid(format!("The policy for {} looks at \"{f}\", which {} does not have.", json!(operation).as_str().unwrap_or_default(), table.name)).code("unknown_field")); } }
        // what cannot become SQL for this table is told now, not when it is first asked
        let nobody = kernel::Ctx::default().policy_context();
        let someone = kernel::caller::policy_context(Some(&kernel::Caller { id: kernel::id(), ..Default::default() }), &kernel::Credential::None, json!({}), &json!({}));
        for ctx in [nobody, someone] { cond.to_sql(&ctx, policies, table, "t", &mut Default::default())?; }
    }
    s.rules()?;
    Ok(())
}
/// Stores a table's settings and what the database does because of them. `None` takes it out of the API.
async fn keep(app: &App, table: &Table, given: Option<TableSettings>) -> Result<()> {
    let Some(s) = given else {
        let client = app.db().await?;
        client.batch_execute(&format!("DROP TRIGGER IF EXISTS pb_events ON public.{}", ident(&table.name))).await?;
        client.execute("DELETE FROM pb.tables WHERE name = $1", &[&table.name]).await?;
        return Ok(());
    };
    fits(app, table, &s)?;
    let name = ident(&table.name);
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    tx.batch_execute("SET LOCAL lock_timeout = '5s'").await?;
    if s.events != table.settings.events || !table.exposed {
        tx.batch_execute(&format!("DROP TRIGGER IF EXISTS pb_events ON public.{name}")).await?;
        if s.events { tx.batch_execute(&format!("CREATE TRIGGER pb_events AFTER INSERT OR UPDATE OR DELETE ON public.{name} FOR EACH ROW EXECUTE FUNCTION pb.capture()")).await?; }
    }
    if s.search != table.settings.search {
        let mut new = table.clone();
        new.settings = s.clone();
        let index = search_index(&table.name);
        tx.batch_execute(&format!("DROP INDEX IF EXISTS public.{index}")).await?;
        if let Some(looked_in) = crate::ask::searched(&new, "") { tx.batch_execute(&format!("CREATE INDEX {index} ON public.{name} USING gin (({looked_in}))")).await?; }
    }
    // "my own rows" is asked all the time: without an index each time reads the whole table
    if let Some(owner) = s.owner_field.as_ref().filter(|_| s.owner_field != table.settings.owner_field) {
        let has: bool = tx.query_one("SELECT EXISTS (SELECT 1 FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = i.indkey[0] WHERE i.indrelid = ('public.' || quote_ident($1))::regclass AND i.indpred IS NULL AND a.attname = $2::text)", &[&table.name, owner]).await?.get(0);
        if !has { tx.batch_execute(&format!("CREATE INDEX ON public.{name} ({})", ident(owner))).await?; }
    }
    tx.execute("INSERT INTO pb.tables (name, settings) VALUES ($1, $2) ON CONFLICT (name) DO UPDATE SET settings = excluded.settings, updated_at = now()", &[&table.name, &serde_json::to_value(&s).map_err(Error::internal)?]).await?;
    tx.commit().await?;
    Ok(())
}
fn search_index(table: &str) -> String { ident(&format!("pb_search_{}", &kernel::crypto::sha256(table)[..16])) }

#[derive(Deserialize)]
pub struct Change { rename: Option<String>, settings: Option<Value>, exposed: Option<bool> }
pub async fn change(State(app): State<Arc<App>>, ctx: Admin, Path(table): Path<String>, Json(body): Json<Change>) -> Result<Json<Table>> {
    let before = found(&app.catalog(), &table)?.clone();
    if let Some(given) = &body.settings {
        // only what is sent changes
        let mut merged = serde_json::to_value(&before.settings).map_err(Error::internal)?;
        let given = given.as_object().ok_or_else(|| Error::invalid("The settings are an object."))?;
        for (key, value) in given { merged[key] = value.clone(); }
        keep(&app, &before, Some(settings(merged)?)).await?;
    } else if body.exposed == Some(true) && !before.exposed { keep(&app, &before, Some(TableSettings::default())).await?; }
    if body.exposed == Some(false) { keep(&app, &before, None).await?; }
    let mut now = table.clone();
    if let Some(new) = body.rename.filter(|n| *n != table) {
        if app.catalog().tables.contains_key(&new) { return Err(Error::conflict(format!("There is a table called \"{new}\" already."))); }
        let mut all = vec![format!("ALTER TABLE public.{} RENAME TO {}", ident(&table), ident(name(&new)?))];
        if !before.settings.search.is_empty() { all.push(format!("ALTER INDEX IF EXISTS public.{} RENAME TO {}", search_index(&table), search_index(&new))); }
        alter(&app, Some(&before), &all).await?;
        app.db().await?.execute("UPDATE pb.tables SET name = $2, updated_at = now() WHERE name = $1", &[&table, &new]).await?;
        now = new;
    }
    app.changed(Changed::Catalog).await?;
    audit(&app.db().await?, &ctx, "table.changed", &table, json!({"name": now, "settings": body.settings, "exposed": body.exposed})).await?;
    Ok(Json(found(&app.catalog(), &now)?.clone()))
}
/// A table's settings after a field got another name, or went. Refused when a policy with a name of its own looks at the old one.
pub fn without(app: &App, table: &Table, old: &str, new: Option<&str>) -> Result<TableSettings> {
    let mut s = table.settings.clone();
    let swap = |list: &mut Vec<String>| *list = list.iter().filter_map(|f| if f == old { new.map(str::to_owned) } else { Some(f.clone()) }).collect();
    swap(&mut s.search); swap(&mut s.hidden); swap(&mut s.readonly);
    if s.owner_field.as_deref() == Some(old) { s.owner_field = new.map(str::to_owned); }
    for (operation, rule) in &mut s.operations {
        let Rule::Policy(p) = rule else { continue };
        if let Some(new) = new { rename_in(p, old, new); }
        if Cond::read(p)?.fields(&app.catalog().policies)?.iter().any(|f| f == old) { return Err(Error::conflict(format!("The policy for {} looks at \"{old}\". Change that first.", json!(operation).as_str().unwrap_or_default())).code("in_use")); }
    }
    Ok(s)
}
/// Stores what [`without`] gave, once the field has changed.
pub async fn moved(app: &App, table: &Table, s: TableSettings) -> Result<()> {
    app.changed(Changed::Catalog).await?;
    if !table.exposed { return Ok(()); }
    let mut now = found(&app.catalog(), &table.name)?.clone();
    // Postgres keeps the search index when a field is renamed, and drops it with the field
    now.settings.search = if s.search.len() == table.settings.search.len() { s.search.clone() } else { vec![] };
    keep(app, &now, Some(s)).await
}
/// A field's name in a policy written on the table itself.
fn rename_in(value: &mut Value, old: &str, new: &str) {
    match value {
        Value::String(s) if s == "owner" => if old == "owner_id" { *value = json!({"owner": new}); },
        Value::String(s) => if let Some(rest) = s.strip_prefix("$record.") && (rest == old || rest.starts_with(&format!("{old}."))) { *s = format!("$record.{new}{}", &rest[old.len()..]); },
        Value::Array(list) => list.iter_mut().for_each(|v| rename_in(v, old, new)),
        Value::Object(map) => for (key, v) in map {
            match key.as_str() {
                "owner" | "org" => { let field = v.as_str().unwrap_or(if key == "owner" { "owner_id" } else { "org_id" }); if field == old { *v = json!(new); } }
                "all" | "any" | "not" => rename_in(v, old, new),
                // a value here may be the word "owner"
                _ => match v { Value::Array(sides) => for side in sides { if side.as_str().is_some_and(|s| s.starts_with('$')) { rename_in(side, old, new); } }, side => if side.as_str().is_some_and(|s| s.starts_with('$')) { rename_in(side, old, new); } },
            }
        },
        _ => {}
    }
}
pub async fn remove(State(app): State<Arc<App>>, ctx: Admin, Path(table): Path<String>) -> Result<StatusCode> {
    let before = found(&app.catalog(), &table)?.clone();
    if let Some(other) = app.catalog().tables.values().find(|t| t.name != table && t.links.iter().any(|l| l.table == table)) { return Err(Error::conflict(format!("{} points at this table. Remove that field first.", other.name)).code("in_use")); }
    alter(&app, Some(&before), &[format!("DROP TABLE public.{}", ident(&table))]).await?;
    app.db().await?.execute("DELETE FROM pb.tables WHERE name = $1", &[&table]).await?;
    app.changed(Changed::Catalog).await?;
    audit(&app.db().await?, &ctx, "table.deleted", &table, json!({"rows": before.rows})).await?;
    Ok(StatusCode::NO_CONTENT)
}
