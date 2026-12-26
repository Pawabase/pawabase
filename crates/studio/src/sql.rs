//! The database as it is: every schema, table and row, SQL by hand, and queries that were saved.

use kernel::{Error, Result, policy::{Params, ident}};
use serde_json::{Map, Value, json};
use crate::{Answer, Asked, S, asked, nothing, number, tables::indexes_of, text};

/// Ours: shown, never changed from here.
const OURS: &str = "('pb', 'auth', 'files', 'fn', 'control', 'realtime', 'tablo', 'studio', 'parked')";
fn schema_of<'a>(q: &'a Asked) -> Result<&'a str> { let s = asked(q, "schema").unwrap_or("public"); crate::shape::check_name(s)?; if s.starts_with("pg_") || s == "information_schema" { return Err(Error::not_found("There is no such schema.")); } Ok(s) }

async fn columns(s: &S, schema: &str, table: &str) -> Result<Vec<Value>> {
    let all = s.rows("SELECT jsonb_build_object('name', a.attname, 'type', format_type(a.atttypid, a.atttypmod), 'nullable', NOT a.attnotnull, 'default', pg_get_expr(d.adbin, d.adrelid), 'primary_key', EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = a.attrelid AND i.indisprimary AND a.attnum = ANY (i.indkey::int2[])))
        FROM pg_attribute a LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum WHERE a.attrelid = to_regclass($1) AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum", &[&format!("{}.{}", ident(schema), ident(table))]).await?;
    if all.is_empty() { Err(Error::not_found(format!("There is no table called \"{table}\"."))) } else { Ok(all) }
}
async fn table(s: &S, schema: &str, table: &str) -> Result<Value> {
    let (full, columns) = (format!("{}.{}", ident(schema), ident(table)), columns(s, schema, table).await?);
    let mut indexes = indexes_of(s, &full).await?;
    for i in &mut indexes { i["name"] = i["physical"].clone(); i["partial"] = json!(!i["predicate"].is_null()); i["auto"] = json!(i["primary"] == true || i["constraint"] == true); }
    let keys = s.rows("SELECT jsonb_build_object('column', a.attname, 'references', jsonb_build_object('table', f.relname, 'column', b.attname), 'table', f.relname, 'to', b.attname) FROM pg_constraint k JOIN pg_class f ON f.oid = k.confrelid
        JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1] JOIN pg_attribute b ON b.attrelid = f.oid AND b.attnum = k.confkey[1] WHERE k.conrelid = to_regclass($1) AND k.contype = 'f'", &[&full]).await?;
    // counted when that is quick, estimated when it is not
    let client = s.db().await?;
    let about: i64 = client.query_one("SELECT reltuples::bigint FROM pg_class WHERE oid = to_regclass($1)", &[&full]).await?.get(0);
    let rows: i64 = if about < 200_000 { client.query_one(&format!("SELECT count(*) FROM {full}"), &[]).await?.get(0) } else { about };
    Ok(json!({"name": table, "schema": if schema == "public" { Value::Null } else { json!(schema) }, "columns": columns, "indexes": indexes, "foreign_keys": keys, "rows": rows, "locked": OURS.contains(&format!("'{schema}'"))}))
}
/// What must not be read on a page, even by the owner.
fn secret(name: &str) -> bool { ["password", "hash", "sealed", "old_sealed", "credential"].contains(&name) }
async fn rows(s: &S, schema: &str, name: &str, q: &Asked) -> Result<Value> {
    let all = columns(s, schema, name).await?;
    let column = |n: &str| if all.iter().any(|c| c["name"] == n) { Ok(ident(n)) } else { Err(Error::invalid(format!("There is no column called \"{n}\"."))) };
    let (limit, offset) = (number(q, "limit", 50, 1, 500), number(q, "offset", 0, 0, 100_000_000));
    let mut params = Params::default();
    let mut only = Vec::new();
    if let Some(c) = asked(q, "filter_column") {
        let c = column(c)?;
        let value = q.get("filter_value").cloned().unwrap_or_default();
        only.push(match asked(q, "filter_op").unwrap_or("contains") { "eq" => format!("t.{c}::text = {}", params.text(value)), "contains" => format!("strpos(lower(t.{c}::text), lower({})) > 0", params.text(value)), "null" => format!("t.{c} IS NULL"), "not_null" => format!("t.{c} IS NOT NULL"), _ => return Err(Error::invalid("A filter is eq, contains, null or not_null.")) });
    }
    if let Some(words) = asked(q, "q") {
        let catalog = s.app.catalog();
        let fields = catalog.tables.get(name).filter(|_| schema == "public").map(|t| t.settings.search.clone()).unwrap_or_default();
        if fields.is_empty() { return Err(Error::invalid(format!("{name} has no columns to search. Choose them in its settings."))); }
        let at = params.text(words.to_owned());
        only.push(format!("({})", fields.iter().map(|f| format!("strpos(lower(t.{}::text), lower({at})) > 0", ident(f))).collect::<Vec<_>>().join(" OR ")));
    }
    let filter = if only.is_empty() { String::new() } else { format!(" WHERE {}", only.join(" AND ")) };
    let order = match asked(q, "sort") { Some(c) => format!(" ORDER BY t.{} {}", column(c)?, if asked(q, "order") == Some("desc") { "DESC NULLS LAST" } else { "ASC" }), None => String::new() };
    let from = format!("{}.{} t", ident(schema), ident(name));
    let data: Vec<Value> = s.db().await?.query(&format!("SELECT to_jsonb(x) FROM (SELECT * FROM {from}{filter}{order} LIMIT {limit} OFFSET {offset}) x"), &params.refs()).await?.iter().map(|r| r.get::<_, Value>(0)).map(|mut r| {
        if schema != "public" && let Some(r) = r.as_object_mut() { for (k, v) in r.iter_mut() { if secret(k) && !v.is_null() { *v = json!("hidden"); } } }
        r
    }).collect();
    let total: Option<i64> = if filter.is_empty() { None } else { Some(s.db().await?.query_one(&format!("SELECT count(*) FROM {from}{filter}"), &params.refs()).await?.get(0)) };
    Ok(json!({"data": data, "limit": limit, "offset": offset, "total": total}))
}
async fn overview(s: &S, q: &Asked) -> Result<Value> {
    let schemas = s.rows(&format!("SELECT jsonb_build_object('name', nspname, 'locked', nspname IN {OURS}) FROM pg_namespace WHERE nspname !~ '^pg_' AND nspname <> 'information_schema' ORDER BY nspname <> 'public', nspname"), &[]).await?;
    let tables = s.rows(&format!("SELECT jsonb_build_object('name', c.relname, 'schema', n.nspname, 'locked', n.nspname IN {OURS}, 'resource', CASE WHEN n.nspname = 'public' THEN (SELECT t.name FROM pb.tables t WHERE t.name = c.relname) END)
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relkind IN ('r', 'p', 'v', 'm') AND n.nspname !~ '^pg_' AND n.nspname <> 'information_schema' ORDER BY n.nspname <> 'public', n.nspname, c.relname"), &[]).await?;
    Ok(json!({"dialect": "postgres", "schema": schema_of(q)?, "schemas": schemas, "tables": tables}))
}
/// Whether SQL only reads. When in doubt it does not; the server holds it to that either way.
fn reads(sql: &str) -> bool { let first = sql.trim_start().split(|c: char| !c.is_ascii_alphabetic()).next().unwrap_or_default().to_ascii_lowercase(); ["select", "with", "explain", "show", "values", "table"].contains(&first.as_str()) }
async fn run(s: &S, body: &Value) -> Result<Value> {
    let sql = text(body, "sql");
    let write = body["allow_write"] == true;
    if !write && !reads(sql) { return Err(Error::invalid("This statement writes. Allow writes to run it.")); }
    let got = s.ask("POST", "/rest/v1/manage/sql", Some(json!({"sql": sql, "write": write}))).await?;
    let names: Vec<String> = got["columns"].as_array().into_iter().flatten().map(|c| text(c, "name").to_owned()).collect();
    let rows: Vec<Value> = got["rows"].as_array().into_iter().flatten().map(|r| Value::Object(names.iter().cloned().zip(r.as_array().cloned().unwrap_or_default()).collect::<Map<_, _>>())).collect();
    if names.is_empty() && write { return Ok(json!({"rows": [], "affected": got["count"]})); }
    Ok(json!({"rows": rows, "columns": names, "truncated": got["more"] == true || got["truncated"] == true}))
}

const SAVED: &str = "jsonb_build_object('id', q.id, 'name', q.name, 'description', coalesce((SELECT k.body->>'description' FROM studio.kept k WHERE k.kind = 'query' AND k.name = q.id), ''), 'sql', q.sql, 'created_by', q.created_by, 'created_at', q.created_at, 'updated_at', q.updated_at)";
pub async fn answer(s: &S, method: &str, p: &[&str], q: &Asked, body: Value) -> Result<Answer> {
    Ok(match (method, &p[1..]) {
        ("GET", []) => overview(s, q).await?,
        ("GET", ["tables", name]) => table(s, schema_of(q)?, name).await?,
        ("GET", ["tables", name, "rows"]) => rows(s, schema_of(q)?, name, q).await?,
        ("DELETE", ["tables", name]) => {
            if schema_of(q)? != "public" { return Err(Error::forbidden("That table is Pawabase's own.")); }
            s.ask("DELETE", &format!("/rest/v1/manage/tables/{}", crate::encode(name)), None).await?;
            json!({"dropped": name})
        }
        ("POST", ["query"]) => run(s, &body).await?,
        ("GET", ["queries"]) => json!({"data": s.rows(&format!("SELECT {SAVED} FROM tablo.saved_queries q ORDER BY q.name LIMIT 500"), &[]).await?}),
        ("POST", ["queries"]) | ("PUT" | "PATCH", ["queries", _]) => {
            let id = if method == "POST" { kernel::id() } else { p[2].to_owned() };
            let (name, sql) = (body["name"].as_str().map(str::trim).filter(|n| !n.is_empty()), body["sql"].as_str().filter(|t| !t.trim().is_empty()));
            let row = if method == "POST" {
                let (Some(name), Some(sql)) = (name, sql) else { return Err(Error::invalid("A saved query needs a name and its SQL.")) };
                s.row(&format!("INSERT INTO tablo.saved_queries AS q (id, name, sql, created_by) VALUES ($1, $2, $3, $4) RETURNING {SAVED}"), &[&id, &name, &sql, &s.ctx.actor()]).await?
            } else { s.row(&format!("UPDATE tablo.saved_queries q SET name = coalesce($2, name), sql = coalesce($3, sql), updated_at = now() WHERE id = $1 RETURNING {SAVED}"), &[&id, &name, &sql]).await? };
            let mut row = row.ok_or_else(|| Error::not_found("There is no such query."))?;
            if let Some(d) = body["description"].as_str() { s.keep("query", &id, &json!({"description": d})).await?; row["description"] = json!(d); }
            row
        }
        ("DELETE", ["queries", id]) => { if s.db().await?.execute("DELETE FROM tablo.saved_queries WHERE id = $1", &[&id]).await? == 0 { return Err(Error::not_found("There is no such query.")); } s.forget("query", id).await?; json!({"deleted": id}) }
        _ => return Err(nothing()),
    }.into())
}
