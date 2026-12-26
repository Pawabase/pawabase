//! Tables as Studio has them: their description, their rows, their indexes and their history.

use axum::http::StatusCode;
use deadpool_postgres::GenericClient;
use kernel::{Error, Result, app::Changed, catalog::Table, db::SQL_ROLE, policy::ident};
use serde_json::{Value, json};
use crate::{Answer, Asked, S, asked, encode, number, nothing, shape::{self, Change, table_name}, text};

const CAN: &str = r#"{"partial": true, "methods": ["btree", "hash", "brin", "hnsw", "ivfflat"], "descending": true, "concurrent": true}"#;
fn can() -> Value { serde_json::from_str(CAN).unwrap_or_default() }
fn missing(name: &str) -> Error { Error::not_found(format!("There is no table called \"{name}\".")) }

impl S {
    fn table(&self, name: &str) -> Result<Table> { self.app.catalog().tables.get(name).cloned().ok_or_else(|| missing(name)) }
    pub async fn definition(&self, name: &str) -> Result<Value> { let t = self.table(name)?; if !t.exposed { return Err(missing(name)); } Ok(shape::define(&t, self.kept_one("table", name).await?.as_ref())) }
    pub async fn definitions(&self) -> Result<Vec<Value>> {
        let (kept, catalog) = (self.kept("table").await?, self.app.catalog());
        let mut all: Vec<&Table> = catalog.tables.values().filter(|t| t.exposed).collect();
        all.sort_by(|a, b| a.name.cmp(&b.name));
        Ok(all.into_iter().map(|t| shape::define(t, kept.iter().find(|k| k["name"] == t.name.as_str()))).collect())
    }
}

/// Runs a plan, all or none.
async fn carry_out(s: &S, table: &str, statements: &[String]) -> Result<()> {
    let mut client = s.db().await?;
    let tx = client.transaction().await?;
    tx.batch_execute("SET LOCAL lock_timeout = '5s'").await?;
    for sql in statements {
        tx.batch_execute(sql).await.map_err(|e| match e.code().map(|c| c.code().to_owned()).as_deref() {
            Some("55P03") => Error::conflict("The table is busy. Try again in a moment.").code("try_again"),
            Some("23502") => Error::invalid(format!("{} has rows without a value. Give it a default, or fill them first.", e.as_db_error().and_then(|d| d.column()).unwrap_or("The column"))),
            Some("23505") => Error::conflict("Some rows have the same value, so it cannot be unique.").code("conflict"),
            _ => e.into(),
        })?;
    }
    // everything in the project's tables belongs to the role that serves them
    if tx.query_one("SELECT to_regclass($1) IS NOT NULL", &[&table_name(table)]).await?.get(0) { tx.batch_execute(&format!("ALTER TABLE {} OWNER TO {SQL_ROLE}", table_name(table))).await?; }
    tx.commit().await?;
    s.app.changed(Changed::Catalog).await
}
struct Entry<'a> { name: &'a str, kind: &'a str, changes: &'a [Change], before: Option<&'a Value>, after: Option<&'a Value>, id: String }
async fn write_down(s: &S, e: Entry<'_>) -> Result<Value> {
    let summary = e.changes.iter().map(|c| c.detail.as_str()).collect::<Vec<_>>().join("; ");
    let (changes, parked): (Vec<Value>, Vec<String>) = (e.changes.iter().map(Change::view).collect(), e.changes.iter().filter_map(|c| c.parked.clone()).collect());
    let number: i32 = s.db().await?.query_one("INSERT INTO studio.changes (id, resource, number, kind, summary, changes, before, after, parked, actor) SELECT $1, $2, coalesce(max(number), 0) + 1, $3, $4, $5, $6, $7, $8, $9 FROM studio.changes WHERE resource = $2 RETURNING number",
        &[&e.id, &e.name, &e.kind, &summary, &json!(changes), &e.before, &e.after, &parked, &s.ctx.actor()]).await?.get(0);
    Ok(json!({"id": e.id, "number": number}))
}
fn undo(changes: &[Value]) -> Vec<String> { changes.iter().rev().flat_map(|c| c["down"].as_array().cloned().unwrap_or_default()).filter_map(|v| v.as_str().map(str::to_owned)).collect() }

/// Makes the table what the definition says, and gives it its access.
async fn save(s: &S, name: &str, body: Value, new: bool) -> Result<Answer> {
    let confirm = body["confirm"].as_str().map(str::to_owned);
    let mut wanted = shape::complete(body, name)?;
    for own in ["confirm", "provision_table", "apply_schema"] { wanted.as_object_mut().expect("checked").remove(own); }
    let catalog = s.app.catalog();
    let there = catalog.tables.get(name).cloned();
    if new && there.as_ref().is_some_and(|t| t.exposed) { return Err(Error::conflict(format!("There is a table called \"{name}\" already.")).code("already_exists")); }
    let id = kernel::id();
    let kept = s.kept_one("table", name).await?;
    // what is there already is only taken in, not changed, the first time
    let before = match &there { Some(t) if t.exposed => Some(shape::define(t, kept.as_ref())), _ => None };
    let changes = match (&there, &before) {
        (Some(t), Some(old)) => shape::plan(&catalog, t, old, &wanted, &id.to_lowercase())?,
        (Some(_), None) => vec![],
        (None, _) if new => shape::create(&catalog, &wanted)?,
        (None, _) => return Err(missing(name)),
    };
    if changes.iter().any(|c| !c.safe) && confirm.as_deref() != Some(name) {
        let list: Vec<Value> = changes.iter().filter(|c| !c.safe).map(Change::view).collect();
        return Ok(Answer::With(StatusCode::CONFLICT, json!({"error": "confirm_required", "message": "This deletes or rewrites data.", "confirm": name, "changes": list})));
    }
    let up: Vec<String> = changes.iter().flat_map(|c| c.up.clone()).collect();
    if !up.is_empty() { carry_out(s, name, &up).await?; }
    let give = async {
        let now = s.table(name)?;
        s.ask("PATCH", &format!("/rest/v1/manage/tables/{}", encode(name)), Some(json!({"settings": shape::settings(&wanted, &now)?}))).await
    };
    if let Err(error) = give.await {
        // what it says about access does not fit: nothing of it is done
        let views: Vec<Value> = changes.iter().map(Change::view).collect();
        if !views.is_empty() { carry_out(s, name, &undo(&views)).await?; }
        return Err(error);
    }
    s.keep("table", name, &wanted).await?;
    let now = s.definition(name).await?;
    if !changes.is_empty() { write_down(s, Entry { name, kind: "apply", changes: &changes, before: before.as_ref(), after: Some(&now), id }).await?; }
    s.audit(if new { "resources.created" } else { "resources.updated" }, name, json!({})).await?;
    Ok(now.into())
}

const CHANGE: &str = "jsonb_build_object('id', c.id, 'resource', c.resource, 'table', c.resource, 'number', c.number, 'kind', c.kind, 'status', c.status, 'source', c.source, 'summary', c.summary, 'changes', c.changes,
    'up', (SELECT coalesce(jsonb_agg(l), '[]') FROM jsonb_array_elements(c.changes) x, jsonb_array_elements(x->'sql') l), 'down', (SELECT coalesce(jsonb_agg(l), '[]') FROM jsonb_array_elements(c.changes) x, jsonb_array_elements(x->'down') l),
    'error', NULL, 'actor', c.actor, 'created_at', c.created_at, 'can_rollback', c.status = 'applied' AND c.kind = 'apply', 'has_parked', cardinality(c.parked) > 0)";
async fn history(s: &S, name: Option<&str>) -> Result<Vec<Value>> { s.rows(&format!("SELECT {CHANGE} FROM studio.changes c WHERE ($1::text IS NULL OR c.resource = $1) AND c.kind <> 'forgotten' ORDER BY c.created_at DESC LIMIT 500"), &[&name]).await }

const INDEXES: &str = "SELECT jsonb_build_object('physical', i.relname, 'unique', x.indisunique, 'primary', x.indisprimary, 'constraint', EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conindid = i.oid), 'method', am.amname, 'size', pg_relation_size(i.oid),
      'definition', pg_get_indexdef(i.oid), 'predicate', pg_get_expr(x.indpred, x.indrelid),
      'columns', (SELECT coalesce(jsonb_agg(coalesce((SELECT a.attname FROM pg_attribute a WHERE a.attrelid = x.indrelid AND a.attnum = k.n), pg_get_indexdef(x.indexrelid, k.at::int, true)) ORDER BY k.at), '[]') FROM unnest(x.indkey::int2[]) WITH ORDINALITY k(n, at)),
      'desc', (SELECT coalesce(jsonb_agg((SELECT a.attname FROM pg_attribute a WHERE a.attrelid = x.indrelid AND a.attnum = k.n) ORDER BY k.at), '[]') FROM unnest(x.indkey::int2[]) WITH ORDINALITY k(n, at) WHERE (x.indoption[(k.at - 1)::int] & 1) = 1))
    FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_am am ON am.oid = i.relam WHERE x.indrelid = to_regclass($1) ORDER BY i.relname";
pub async fn indexes_of(s: &S, table: &str) -> Result<Vec<Value>> { s.rows(INDEXES, &[&table]).await }
async fn indexes(s: &S, d: &Value) -> Result<Vec<Value>> {
    let name = text(d, "name");
    let declared: Vec<(String, String)> = d["indexes"].as_array().into_iter().flatten().filter_map(|i| Some((text(i, "name").to_owned(), shape::declared(name, i).ok()?.0))).collect();
    Ok(indexes_of(s, &table_name(name)).await?.into_iter().map(|mut i| {
        let physical = text(&i, "physical").to_owned();
        let mine = declared.iter().find(|x| x.1 == physical).map(|x| x.0.clone());
        let origin = if mine.is_some() { "declared" } else if i["primary"] == true || i["constraint"] == true || physical.starts_with("pb_search_") { "system" } else if physical.starts_with("ix_") || physical.starts_with("ux_") || i["columns"] == json!([d["owner_field"]]) { "field" } else { "external" };
        i["name"] = json!(mine.unwrap_or_else(|| physical.clone()));
        i["partial"] = json!(!i["predicate"].is_null());
        i["state"] = json!("ok");
        i["origin"] = json!(origin);
        i["droppable"] = json!(origin == "external");
        i
    }).collect())
}
/// A table always is what its description says: the description is read from it.
async fn report(s: &S, d: &Value) -> Result<Value> {
    let name = text(d, "name");
    let last = s.row("SELECT jsonb_build_object('number', number, 'summary', summary, 'at', created_at, 'actor', actor) FROM studio.changes WHERE resource = $1 AND status = 'applied' ORDER BY number DESC LIMIT 1", &[&name]).await?;
    let parked = s.rows("SELECT jsonb_build_object('id', c.id, 'number', c.number, 'summary', c.summary, 'at', c.created_at, 'name', p) FROM studio.changes c, unnest(c.parked) p WHERE c.resource = $1 AND c.status = 'applied' AND c.kind = 'apply'", &[&name]).await?;
    let table = s.table(name)?;
    Ok(json!({"resource": name, "table": name, "state": "in_sync", "exists": true, "dropped": false, "changes": [], "external": [], "since": last.as_ref().map(|l| json!({"number": l["number"], "at": l["at"]})), "proposal": null, "pending": 0, "destructive": 0,
        "retained": parked, "indexes": indexes(s, d).await?, "index_capabilities": can(), "columns": table.columns.iter().map(|c| json!({"name": c.name, "type": c.ty})).collect::<Vec<_>>(), "last_applied": last}))
}

/// A record's body as Studio writes it goes straight to the data API.
fn record(name: &str, id: Option<&str>) -> String { match id { Some(id) => format!("/rest/v1/{}/{}", encode(name), encode(id)), None => format!("/rest/v1/{}", encode(name)) } }

async fn export(s: &S, d: &Value, q: &Asked) -> Result<Value> {
    let name = text(d, "name");
    let limit = number(q, "limit", 50_000, 1, 200_000);
    let t = table_name(name);
    let table = s.table(name)?;
    let data = s.rows(&format!("SELECT to_jsonb(t) FROM {t} t ORDER BY {} LIMIT $1", ident(text(d, "primary_key"))), &[&limit]).await?;
    let total: i64 = s.db().await?.query_one(&format!("SELECT count(*) FROM {t}"), &[]).await?.get(0);
    Ok(json!({"resource": name, "columns": table.columns.iter().map(|c| &c.name).collect::<Vec<_>>(), "data": data, "total": total, "truncated": total > data.len() as i64}))
}
/// Rows from a file. Each is tried by itself, so one that does not fit leaves the others alone.
async fn import(s: &S, d: &Value, body: Value) -> Result<Value> {
    let name = text(d, "name");
    let rows = body["rows"].as_array().filter(|r| (1..=2000).contains(&r.len())).ok_or_else(|| Error::invalid("Send 1 to 2000 rows at a time."))?;
    let (upsert, dry, events) = (body["mode"] == "upsert", body["dry_run"] == true, body["emit_events"] == true);
    let table = s.table(name)?;
    let (t, key) = (table_name(name), text(d, "primary_key").to_owned());
    let (mut created, mut updated, mut errors, mut failed) = (0, 0, Vec::new(), 0);
    let mut client = s.db().await?;
    let mut tx = client.transaction().await?;
    // the only thing in this transaction that looks at who asks
    tx.execute("SELECT set_config('pb.context', $1, true)", &[&s.ctx.cause()]).await?;
    if !events && table.settings.events { tx.batch_execute(&format!("ALTER TABLE {t} DISABLE TRIGGER pb_events")).await?; }
    for (at, row) in rows.iter().enumerate() {
        let Some(given) = row.as_object() else { failed += 1; continue };
        let columns: Vec<&String> = given.iter().filter(|(_, v)| !v.is_null()).map(|(k, _)| k).collect();
        let step = tx.savepoint("one").await?;
        let made: Result<bool> = async {
            if let Some(bad) = columns.iter().find(|c| table.column(c).is_none()) { return Err(Error::invalid(format!("There is no column called {bad}."))); }
            let names = columns.iter().map(|c| ident(c)).collect::<Vec<_>>().join(", ");
            if columns.is_empty() { return Err(Error::invalid("The row is empty.")); }
            let set = columns.iter().filter(|c| ***c != key).map(|c| format!("{0} = excluded.{0}", ident(c))).collect::<Vec<_>>().join(", ");
            let both = if upsert && columns.contains(&&key) && !set.is_empty() { format!(" ON CONFLICT ({}) DO UPDATE SET {set}", ident(&key)) } else { String::new() };
            Ok(step.query_one(&format!("INSERT INTO {t} ({names}) SELECT {names} FROM jsonb_populate_record(NULL::{t}, $1){both} RETURNING (xmax = 0)"), &[row]).await?.get(0))
        }.await;
        match made { Ok(new) => { if new { created += 1; } else { updated += 1; } step.commit().await?; } Err(error) => { step.rollback().await?; failed += 1; if errors.len() < 100 { errors.push(json!({"row": at + 1, "error": error.message})); } } }
    }
    if !events && table.settings.events { tx.batch_execute(&format!("ALTER TABLE {t} ENABLE TRIGGER pb_events")).await?; }
    if dry { tx.rollback().await?; } else { tx.commit().await?; drop(client); s.app.events.wake(); s.audit("resource.imported", name, json!({"created": created, "updated": updated, "failed": failed})).await?; }
    Ok(json!({"created": created, "updated": updated, "failed": failed, "errors": errors, "rows": [], "dry_run": dry}))
}

/// Puts a table aside with its rows and what was said about it.
async fn delete(s: &S, name: &str, confirm: Option<&str>) -> Result<Value> {
    if confirm != Some(name) { return Err(Error::invalid(format!("Send confirm: \"{name}\" to delete the table."))); }
    let before = s.definition(name).await?;
    if let Some(other) = s.app.catalog().tables.values().find(|t| t.name != name && t.links.iter().any(|l| l.table == name)) { return Err(Error::conflict(format!("{} points at this table. Remove that column first.", other.name)).code("in_use")); }
    let id = kernel::id();
    let aside = format!("t_{}", id.to_lowercase());
    let up = vec![format!("DROP TRIGGER IF EXISTS pb_events ON {}", table_name(name)), format!("ALTER TABLE {} RENAME TO {}", table_name(name), ident(&aside)), format!("ALTER TABLE {} SET SCHEMA parked", table_name(&aside))];
    let down = vec![format!("ALTER TABLE parked.{} SET SCHEMA public", ident(&aside)), format!("ALTER TABLE {} RENAME TO {}", table_name(&aside), ident(name))];
    let change = Change { op: "drop_table", column: None, index: None, detail: format!("Delete table {name}"), safe: false, up: up.clone(), down, parked: Some(format!("parked.{}", ident(&aside))) };
    s.db().await?.execute("DELETE FROM pb.tables WHERE name = $1", &[&name]).await?;
    if let Err(error) = carry_out(s, name, &up).await { s.db().await?.execute("INSERT INTO pb.tables (name, settings) VALUES ($1, $2) ON CONFLICT DO NOTHING", &[&name, &json!(s.app.catalog().tables.get(name).map(|t| t.settings.clone()))]).await?; return Err(error); }
    s.forget("table", name).await?;
    let made = write_down(s, Entry { name, kind: "delete", changes: &[change], before: Some(&before), after: None, id }).await?;
    s.audit("resources.deleted", name, json!({"migration": made["id"]})).await?;
    Ok(json!({"deleted": name, "migration": made}))
}
async fn deleted(s: &S) -> Result<Vec<Value>> {
    s.rows("SELECT jsonb_build_object('id', c.id, 'name', c.resource, 'table', c.resource, 'columns', jsonb_array_length(c.before->'fields'), 'rows', (SELECT greatest(k.reltuples, 0)::bigint FROM pg_class k WHERE k.oid = to_regclass(c.parked[1])), 'deleted_at', c.created_at, 'actor', c.actor)
        FROM studio.changes c WHERE c.kind = 'delete' AND c.status = 'applied' AND to_regclass(c.parked[1]) IS NOT NULL ORDER BY c.created_at DESC LIMIT 200", &[]).await
}
struct Row { resource: String, changes: Vec<Value>, before: Option<Value>, parked: Vec<String>, number: i32 }
async fn entry(s: &S, id: &str, kind: &str) -> Result<Row> {
    let r = s.db().await?.query_opt("SELECT resource, changes, before, parked, number FROM studio.changes WHERE id = $1 AND kind = $2 AND status = 'applied'", &[&id, &kind]).await?.ok_or_else(|| Error::not_found("There is no such change, or it was undone already."))?;
    Ok(Row { resource: r.get(0), changes: serde_json::from_value(r.get(1)).unwrap_or_default(), before: r.get(2), parked: r.get(3), number: r.get(4) })
}
async fn settle(s: &S, name: &str, d: &Value) -> Result<()> {
    let now = s.table(name)?;
    s.ask("PATCH", &format!("/rest/v1/manage/tables/{}", encode(name)), Some(json!({"settings": shape::settings(d, &now)?}))).await?;
    s.keep("table", name, d).await?;
    Ok(())
}
async fn bring_back(s: &S, id: &str) -> Result<Value> {
    let row = entry(s, id, "delete").await?;
    if s.app.catalog().tables.contains_key(&row.resource) { return Err(Error::conflict(format!("There is another table called \"{}\" now.", row.resource)).code("already_exists")); }
    carry_out(s, &row.resource, &undo(&row.changes)).await?;
    settle(s, &row.resource, row.before.as_ref().unwrap_or(&Value::Null)).await?;
    s.db().await?.execute("UPDATE studio.changes SET status = 'rolled_back' WHERE id = $1", &[&id]).await?;
    s.audit("resources.restored", &row.resource, json!({"migration": id})).await?;
    Ok(json!({"restored": row.resource, "migration": {"id": id, "number": row.number}}))
}
async fn roll_back(s: &S, name: &str, id: &str) -> Result<Value> {
    let row = entry(s, id, "apply").await?;
    if row.resource != name { return Err(nothing()); }
    let newest: i32 = s.db().await?.query_one("SELECT max(number) FROM studio.changes WHERE resource = $1 AND kind = 'apply' AND status = 'applied'", &[&name]).await?.get(0);
    if newest != row.number { return Err(Error::conflict("Undo the later changes first: they were made on top of this one.").code("conflict")); }
    let Some(before) = &row.before else { return Err(Error::conflict("This made the table. Delete the table instead.").code("conflict")) };
    // the access may name a column that goes
    s.ask("PATCH", &format!("/rest/v1/manage/tables/{}", encode(name)), Some(json!({"settings": {"operations": {}, "owner_field": null, "search": [], "hidden": [], "readonly": []}}))).await?;
    carry_out(s, name, &undo(&row.changes)).await?;
    settle(s, name, before).await?;
    s.db().await?.execute("UPDATE studio.changes SET status = 'rolled_back' WHERE id = $1", &[&id]).await?;
    s.audit("resource.rolled_back", name, json!({"migration": id})).await?;
    Ok(json!({"id": id, "number": row.number, "status": "rolled_back"}))
}
async fn purge(s: &S, which: &str, value: &str) -> Result<Vec<String>> {
    let client = s.db().await?;
    let rows = client.query(&format!("SELECT id, parked, kind FROM studio.changes WHERE {which} = $1 AND cardinality(parked) > 0"), &[&value]).await?;
    let mut gone = Vec::new();
    for r in rows {
        for p in r.get::<_, Vec<String>>(1) { client.batch_execute(&format!("DROP TABLE IF EXISTS {p} CASCADE")).await?; gone.push(p); }
        // it cannot be undone any more
        client.execute("UPDATE studio.changes SET parked = '{}', status = 'final', kind = CASE WHEN kind = 'delete' THEN 'forgotten' ELSE kind END WHERE id = $1", &[&r.get::<_, String>(0)]).await?;
    }
    Ok(gone)
}
async fn outside(s: &S) -> Result<Value> {
    let catalog = s.app.catalog();
    let mut all: Vec<&Table> = catalog.tables.values().filter(|t| !t.exposed).collect();
    all.sort_by(|a, b| a.name.cmp(&b.name));
    Ok(json!({"data": all.into_iter().map(|t| {
        let d = shape::define(t, None);
        let definition = t.primary_key.as_ref().map(|key| json!({"primary_key": key, "id_type": d["id_type"], "timestamps": d["timestamps"], "fields_": d["fields"]}));
        let kind = |n: &str| shape::fields(&d).iter().find(|f| f["name"] == n).map_or(json!("id"), |f| f["type"].clone());
        json!({"table": t.name, "rows": t.rows, "columns": t.columns.iter().map(|c| json!({"name": c.name, "type": c.ty, "field_type": kind(&c.name), "nullable": c.nullable})).collect::<Vec<_>>(),
            "problem": if definition.is_none() { json!("It has no primary key of one column, so its rows cannot be told apart.") } else { Value::Null }, "definition": definition, "skipped": []})
    }).collect::<Vec<_>>()}))
}

pub async fn answer(s: &S, method: &str, p: &[&str], q: &Asked, body: Value) -> Result<Answer> {
    Ok(match (method, p) {
        ("GET", ["resources"]) => json!({"data": s.definitions().await?}),
        ("POST", ["resources"]) => { let name = text(&body, "name").trim().to_owned(); return save(s, &name, body, true).await; }
        ("GET", ["resources", name]) => s.definition(name).await?,
        ("PUT" | "PATCH", ["resources", name]) => {
            let mut now = s.definition(name).await?;
            if method == "PATCH" { if let (Some(now), Some(new)) = (now.as_object_mut(), body.as_object()) { for (k, v) in new { now.insert(k.clone(), v.clone()); } } } else { now = body; }
            if now["name"].as_str().is_some_and(|n| n != *name) { return Err(Error::invalid("A table keeps its name: programs use it by that.")); }
            return save(s, name, now, false).await;
        }
        ("POST", ["resources", name, "delete"]) => delete(s, name, body["confirm"].as_str()).await?,
        ("DELETE", ["resources", name]) => delete(s, name, Some(name)).await?,
        ("GET", ["resources", name, "schema"]) => report(s, &s.definition(name).await?).await?,
        ("POST", ["resources", name, "schema", "apply" | "acknowledge"]) => report(s, &s.definition(name).await?).await?,
        ("POST", ["resources", name, "schema", "purge"]) => { if body["confirm"] != *name { return Err(Error::invalid(format!("Send confirm: \"{name}\" to remove it for good."))); } let gone = purge(s, "resource", name).await?; s.audit("resource.purged", name, json!({"removed": gone.len()})).await?; json!({"removed": gone}) }
        ("GET", ["resources", name, "indexes"]) => { let d = s.definition(name).await?; json!({"data": indexes(s, &d).await?, "capabilities": can(), "pending": [], "table_exists": true}) }
        ("POST", ["resources", name, "indexes", index, "drop"]) => {
            let d = s.definition(name).await?;
            if body["confirm"] != *name { return Err(Error::invalid(format!("Send confirm: \"{name}\" to drop the index."))); }
            if !indexes(s, &d).await?.iter().any(|i| i["physical"] == *index && i["droppable"] == true) { return Err(Error::not_found("There is no such index that can be dropped here.")); }
            carry_out(s, name, &[format!("DROP INDEX public.{}", ident(index))]).await?;
            s.audit("resource.index_dropped", name, json!({"index": index})).await?;
            json!({"dropped": index})
        }
        ("GET", ["resources", name, "migrations"]) => { s.definition(name).await?; json!({"data": history(s, Some(name)).await?}) }
        ("POST", ["resources", name, "migrations", id, "rollback"]) => roll_back(s, name, id).await?,
        ("POST", ["resources", _, "migrations", id, "restore"]) => bring_back(s, id).await?,
        ("GET", ["resources", name, "export"]) => export(s, &s.definition(name).await?, q).await?,
        ("POST", ["resources", name, "import"]) => import(s, &s.definition(name).await?, body).await?,
        ("GET", ["resources", name, "records"]) => { let q: Vec<String> = q.iter().map(|(k, v)| format!("{}={}", encode(k), encode(v))).collect(); s.get(&format!("{}?{}", record(name, None), q.join("&"))).await? }
        ("POST", ["resources", name, "records"]) => s.ask("POST", &record(name, None), Some(body)).await?,
        ("PATCH", ["resources", name, "records", id]) => s.ask("PATCH", &record(name, Some(id)), Some(body)).await?,
        ("DELETE", ["resources", name, "records", id]) => { s.ask("DELETE", &record(name, Some(id)), None).await?; json!({"deleted": id}) }
        ("GET", ["schema"]) => { let mut all = Vec::new(); for d in s.definitions().await? { all.push(report(s, &d).await?); } json!({"total": all.len(), "resources": all, "pending": 0, "external": 0}) }
        ("GET", ["schema", "migrations"]) => json!({"data": history(s, asked(q, "resource")).await?, "pending": []}),
        ("GET", ["schema", "tables"]) => outside(s).await?,
        ("GET", ["schema", "deleted"]) => json!({"data": deleted(s).await?}),
        ("POST", ["schema", "deleted", id, "restore"]) => bring_back(s, id).await?,
        ("DELETE", ["schema", "deleted", id]) => { let row = entry(s, id, "delete").await?; let _ = row.parked; purge(s, "id", id).await?; s.audit("resource.purged", &row.resource, json!({"migration": id})).await?; json!({"removed": row.resource}) }
        _ => return Err(nothing()),
    }.into())
}
