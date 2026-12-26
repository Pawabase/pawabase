//! What a table is, as Studio describes it, and what has to be done to the database for it to be so.

use std::collections::HashSet;
use kernel::{Error, Result, catalog::{Catalog, Column, Operation, Rule, Table}, policy::ident};
use serde_json::{Map, Value, json};
use crate::{policy::translate, text};

pub const TIMES: [&str; 2] = ["created_at", "updated_at"];
const JSON: [&str; 4] = ["json", "array", "object", "ref"];

pub fn literal(value: &Value) -> String {
    match value { Value::Null => "NULL".into(), Value::Bool(b) => b.to_string(), Value::Number(n) => n.to_string(), Value::String(s) => format!("'{}'", s.replace('\'', "''").replace('\0', "")), other => format!("'{}'", other.to_string().replace('\'', "''")) }
}
pub fn table_name(name: &str) -> String { format!("public.{}", ident(name)) }
pub fn check_name(name: &str) -> Result<()> {
    let fits = name.len() <= 63 && name.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_') && name.chars().all(|c| c.is_ascii_alphanumeric() || c == '_');
    if fits { Ok(()) } else { Err(Error::invalid(format!("\"{name}\" cannot be a name: use letters, digits and _, and start with a letter.")).code("validation_failed")) }
}
fn whole(f: &Value, name: &str) -> Option<i64> { f[name].as_i64().or_else(|| f[name].as_f64().map(|n| n as i64)) }

/// How a field is stored.
pub fn stored(f: &Value) -> Result<String> {
    let kind = f["type"].as_str().unwrap_or("string");
    Ok(match kind {
        "string" => format!("character varying({})", whole(f, "max_length").filter(|n| (1..=10_000).contains(n)).unwrap_or(255)),
        "email" => "character varying(320)".into(), "text" | "url" | "ulid" => "text".into(), "integer" => "bigint".into(), "number" => "double precision".into(), "boolean" => "boolean".into(),
        "datetime" => "timestamp with time zone".into(), "date" => "date".into(), "uuid" => "uuid".into(),
        "vector" => format!("vector({})", whole(f, "dimensions").filter(|n| (1..=16_000).contains(n)).ok_or_else(|| Error::invalid(format!("{}: say how many numbers a vector has.", text(f, "name"))))?),
        other if JSON.contains(&other) => "jsonb".into(),
        other => return Err(Error::invalid(format!("There is no type called \"{other}\"."))),
    })
}
/// The field a column would be, for one made outside Studio.
fn read(c: &Column) -> Value {
    let ty = c.ty.as_str();
    let size = |start: &str| ty.strip_prefix(start).and_then(|r| r.strip_suffix(')')).and_then(|n| n.parse::<i64>().ok());
    let kind = match ty {
        "smallint" | "integer" | "bigint" => "integer", "real" | "double precision" => "number", "boolean" => "boolean", "date" => "date", "uuid" => "uuid", "json" | "jsonb" => "json",
        t if t.starts_with("numeric") => "number", t if t.starts_with("timestamp") => "datetime", t if t.starts_with("vector") => "vector", t if t.starts_with("character varying(") => "string", _ => "text",
    };
    let mut f = json!({"name": c.name, "type": kind});
    if let Some(n) = size("character varying(") { f["max_length"] = json!(n); }
    if let Some(n) = size("vector(") { f["dimensions"] = json!(n); }
    f
}
/// A default as a value, when it is one.
fn plain(default: &str) -> Option<Value> {
    if let Some((v, _)) = default.strip_prefix('\'').and_then(|t| t.rsplit_once('\'')) { return Some(if default.ends_with("jsonb") || default.ends_with("json") { serde_json::from_str(&v.replace("''", "'")).unwrap_or(json!(v)) } else { json!(v.replace("''", "'")) }); }
    serde_json::from_str::<Value>(default.trim_matches(['(', ')'])).ok().filter(|v| v.is_number() || v.is_boolean())
}
fn id_type(table: &Table, key: &str) -> &'static str {
    match table.column(key).map(|c| c.ty.as_str()) { Some("uuid") => "uuid", Some("smallint" | "integer" | "bigint") => "integer", _ => "ulid" }
}

/// A table as Studio shows it: what the database says, with what was written about it beside that.
pub fn define(table: &Table, kept: Option<&Value>) -> Value {
    let none = json!({});
    let k = kept.unwrap_or(&none);
    let key = table.primary_key.clone().unwrap_or_else(|| "id".into());
    let has = |n: &str| table.column(n).is_some();
    let timestamps = k["timestamps"].as_bool().unwrap_or(true) && TIMES.iter().all(|n| has(n));
    let old = |name: &str| k["fields"].as_array().and_then(|l| l.iter().find(|f| f["name"] == name)).cloned();
    let mut fields: Vec<Value> = table.columns.iter().filter(|c| c.name != key && !(timestamps && TIMES.contains(&c.name.as_str())) && !c.generated).map(|c| {
        // what was written stands while the column is still of that type
        let known = old(&c.name).filter(|f| stored(f).is_ok_and(|t| t == c.ty));
        let mine = known.is_some();
        let mut f = known.unwrap_or_else(|| read(c));
        let m = f.as_object_mut().expect("a field");
        if c.unique { m.insert("unique".into(), json!(true)); } else { m.remove("unique"); }
        if c.nullable { m.remove("required"); } else if c.default.is_none() || mine && m.get("required") == Some(&json!(true)) { m.insert("required".into(), json!(true)); }
        match c.default.as_deref().and_then(plain) { Some(v) => { m.insert("default".into(), v); } None => { m.remove("default"); } }
        if let Some(comment) = &c.comment && !mine { m.insert("description".into(), json!(comment)); }
        if table.settings.hidden.contains(&c.name) { m.insert("write_only".into(), json!(true)); } else { m.remove("write_only"); }
        if table.settings.readonly.contains(&c.name) { m.insert("read_only".into(), json!(true)); } else { m.remove("read_only"); }
        f
    }).collect();
    // in the order they were put in
    if let Some(order) = k["fields"].as_array() { let at = |f: &Value| order.iter().position(|o| o["name"] == f["name"]).unwrap_or(usize::MAX); fields.sort_by_key(at); }
    let owner = table.settings.owner_field.clone();
    let mut operations = Map::new();
    for op in Operation::ALL {
        let name = json!(op).as_str().unwrap_or_default().to_owned();
        if let Some(Rule::Policy(now)) = table.settings.operations.get(&op) {
            let was = k["operations"][&name].get("policy").filter(|p| translate(p, owner.as_deref()).ok().as_ref() == Some(now)).cloned();
            let search = if op == Operation::List && !table.settings.search.is_empty() { json!({"fields": table.settings.search}) } else { Value::Null };
            operations.insert(name, json!({"enabled": true, "policy": was.unwrap_or_else(|| now.clone()), "search": search}));
        }
    }
    let mut relations: Vec<Value> = k["relations"].as_array().cloned().unwrap_or_default().into_iter().filter(|r| r["type"] != "belongs_to" || has(text(r, "field"))).collect();
    for l in &table.links { if !relations.iter().any(|r| r["field"] == l.column.as_str()) { relations.push(json!({"name": l.column.strip_suffix("_id").unwrap_or(&l.table), "type": "belongs_to", "field": l.column, "resource": l.table})); } }
    let or = |name: &str, other: Value| k.get(name).filter(|v| !v.is_null()).cloned().unwrap_or(other);
    json!({"id": or("id", json!(table.name)), "name": table.name, "description": or("description", json!("")), "table": table.name, "primary_key": key, "id_type": id_type(table, &key), "operations": operations, "relations": relations,
        "transformer": k["transformer"], "cache_ttl": or("cache_ttl", json!(0)), "rate_limit": or("rate_limit", json!({})), "events": k["events"].as_bool().unwrap_or(table.settings.events), "realtime": k["realtime"].as_bool().unwrap_or(false) && table.settings.events,
        "capture": or("capture", json!(false)), "timestamps": timestamps, "owner_field": owner, "indexes": or("indexes", json!([])), "tags": or("tags", json!([])), "fields": fields, "created_at": k["created_at"], "updated_at": k["updated_at"]})
}

/// A definition someone sent, completed and checked.
pub fn complete(mut d: Value, name: &str) -> Result<Value> {
    if !d.is_object() { return Err(Error::invalid("A table is described by an object.")); }
    let fits = name.len() <= 63 && name.starts_with(|c: char| c.is_ascii_lowercase()) && name.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_');
    if !fits || name == "batch" || name == "manage" { return Err(Error::invalid(format!("\"{name}\" cannot be a table's name: use small letters, digits and _, and start with a letter."))); }
    d["name"] = json!(name);
    d["table"] = json!(name);
    for (key, usual) in [("primary_key", json!("id")), ("id_type", json!("ulid")), ("fields", json!([])), ("operations", json!({})), ("relations", json!([])), ("indexes", json!([])), ("timestamps", json!(true)), ("events", json!(true)), ("realtime", json!(false)), ("description", json!(""))] {
        if d.get(key).is_none_or(Value::is_null) { d[key] = usual; }
    }
    if !["ulid", "uuid", "integer"].contains(&text(&d, "id_type")) { return Err(Error::invalid("An id is a ulid, a uuid or an integer.")); }
    let key = text(&d, "primary_key").to_owned();
    let times = d["timestamps"] == true;
    let owner = d["owner_field"].as_str().map(str::to_owned).filter(|o| !o.is_empty());
    let fields = d["fields"].as_array_mut().ok_or_else(|| Error::invalid("\"fields\" is a list."))?;
    fields.retain(|f| f["name"] != key.as_str() && !(times && TIMES.iter().any(|t| f["name"] == *t)));
    // whose a record is, is a column like any other
    if let Some(owner) = &owner && *owner != key && !fields.iter().any(|f| f["name"] == owner.as_str()) { fields.push(json!({"name": owner, "type": "string"})); }
    let mut seen = HashSet::from([key.clone()]);
    if times { seen.extend(TIMES.map(str::to_owned)); }
    for f in fields.iter() {
        let n = text(f, "name");
        check_name(n)?;
        if !seen.insert(n.to_owned()) { return Err(Error::invalid(format!("There are two columns called \"{n}\"."))); }
        stored(f)?;
    }
    check_name(&key)?;
    d["owner_field"] = json!(owner);
    Ok(d)
}
pub fn fields(d: &Value) -> &[Value] { d["fields"].as_array().map_or(&[], Vec::as_slice) }
fn field<'a>(d: &'a Value, name: &str) -> Option<&'a Value> { fields(d).iter().find(|f| f["name"] == name) }

/// The settings the data API needs for a definition.
pub fn settings(d: &Value, catalog: &Table) -> Result<Value> {
    let owner = d["owner_field"].as_str();
    let mut operations = Map::new();
    for op in Operation::ALL {
        let name = json!(op).as_str().unwrap_or_default().to_owned();
        let o = &d["operations"][&name];
        operations.insert(name, if o["enabled"] == true { translate(&o["policy"], owner)? } else { json!(false) });
    }
    let textual = |n: &str| catalog.column(n).is_some_and(|c| c.ty == "text" || c.ty.starts_with("character varying"));
    let search: Vec<&str> = d["operations"]["list"]["search"]["fields"].as_array().into_iter().flatten().filter_map(Value::as_str).filter(|n| textual(n)).collect();
    let with = |flag: &str| fields(d).iter().filter(|f| f[flag] == true).map(|f| f["name"].clone()).collect::<Vec<_>>();
    Ok(json!({"operations": operations, "owner_field": owner, "events": d["events"] == true || d["realtime"] == true, "search": search, "hidden": with("write_only"), "readonly": with("read_only")}))
}

/// One thing done to the database, and how to undo it.
#[derive(Clone)]
pub struct Change { pub op: &'static str, pub column: Option<String>, pub index: Option<String>, pub detail: String, pub safe: bool, pub up: Vec<String>, pub down: Vec<String>, pub parked: Option<String> }
impl Change {
    fn new(op: &'static str, column: Option<&str>, detail: String, up: Vec<String>, down: Vec<String>) -> Self { Self { op, column: column.map(Into::into), index: None, detail, safe: true, up, down, parked: None } }
    pub fn id(&self) -> String { format!("{}:{}", self.op, self.index.as_deref().or(self.column.as_deref()).unwrap_or_default()) }
    pub fn view(&self) -> Value { json!({"id": self.id(), "op": self.op, "sql": self.up, "down": self.down, "safe": self.safe, "column": self.column, "index": self.index, "detail": self.detail}) }
}

/// What a value must look like, as Postgres can check it.
fn rule(f: &Value) -> Option<String> {
    let (name, kind) = (ident(text(f, "name")), f["type"].as_str().unwrap_or("string"));
    let mut all: Vec<String> = Vec::new();
    if let Some(list) = f["enum"].as_array().filter(|l| !l.is_empty()) { all.push(format!("{name} IN ({})", list.iter().map(literal).collect::<Vec<_>>().join(", "))); }
    if ["string", "text", "email", "url"].contains(&kind) {
        if let Some(n) = whole(f, "min_length").filter(|n| *n > 0) { all.push(format!("char_length({name}) >= {n}")); }
        if let Some(n) = whole(f, "max_length").filter(|n| *n > 0 && kind != "string") { all.push(format!("char_length({name}) <= {n}")); }
        if let Some(p) = f["pattern"].as_str().filter(|p| !p.is_empty()) { all.push(format!("{name} ~ {}", literal(&json!(p)))); }
    }
    if ["integer", "number"].contains(&kind) { for (key, sign) in [("minimum", ">="), ("maximum", "<="), ("exclusive_minimum", ">"), ("exclusive_maximum", "<")] { if f[key].is_number() { all.push(format!("{name} {sign} {}", f[key])); } } }
    match kind {
        "email" => all.push(format!(r"{name} ~ '^[^@\s]+@[^@\s]+\.[^@\s]+$'")), "url" => all.push(format!("{name} ~ '^https?://[^[:space:]]+$'")),
        "array" => { all.push(format!("jsonb_typeof({name}) = 'array'")); if let Some(l) = f["items"]["enum"].as_array().filter(|l| !l.is_empty()) { all.push(format!("{name} <@ {}::jsonb", literal(&json!(l)))); } }
        "object" => all.push(format!("jsonb_typeof({name}) = 'object'")), _ => {}
    }
    (!all.is_empty()).then(|| all.join(" AND "))
}
fn rule_name(column: &str) -> String { ident(&format!("pb_rule_{}", column.chars().take(50).collect::<String>())) }
fn default_sql(f: &Value) -> Result<Option<String>> { let ty = stored(f)?; Ok(f.get("default").filter(|v| !v.is_null()).map(|v| if ty == "jsonb" { format!("{}::jsonb", literal(&json!(v.to_string()))) } else { format!("{}::{ty}", literal(v)) })) }
fn required(f: &Value) -> bool { f["required"] == true && f["nullable"] != true }
fn column_sql(f: &Value) -> Result<String> {
    let mut out = format!("{} {}", ident(text(f, "name")), stored(f)?);
    if let Some(d) = default_sql(f)? { out += &format!(" DEFAULT {d}"); }
    if required(f) { out += " NOT NULL"; }
    if f["unique"] == true { out += " UNIQUE"; }
    if let Some(rule) = rule(f) { out += &format!(" CONSTRAINT {} CHECK ({rule})", rule_name(text(f, "name"))); }
    Ok(out)
}
fn short(table: &str, rest: &str) -> String {
    let full = format!("{table}_{rest}");
    if full.len() <= 55 { full } else { format!("{}_{}", full.chars().take(46).collect::<String>(), &kernel::crypto::sha256(&full)[..8]) }
}
fn field_index(table: &str, column: &str) -> String { short(&format!("ix_{table}"), column) }

/// An index that was declared: its name in the database, which changes when anything about it does, and the SQL.
pub fn declared(table: &str, i: &Value) -> Result<(String, String)> {
    let name = text(i, "name");
    if !(name.len() <= 30 && name.starts_with(|c: char| c.is_ascii_lowercase()) && name.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_')) { return Err(Error::invalid("An index's name is small letters, digits and _, up to 30.")); }
    let method = i["method"].as_str().unwrap_or("btree");
    if !["btree", "hash", "brin", "gin", "hnsw", "ivfflat"].contains(&method) { return Err(Error::invalid(format!("There is no index called {method}."))); }
    let near = ["hnsw", "ivfflat"].contains(&method);
    let ops = match i["metric"].as_str().unwrap_or("cosine") { "l2" => "vector_l2_ops", "ip" => "vector_ip_ops", _ => "vector_cosine_ops" };
    let columns: Vec<String> = i["columns"].as_array().into_iter().flatten().map(|c| { let n = c.as_str().unwrap_or_else(|| text(c, "name")); check_name(n)?; Ok(format!("{}{}", ident(n), if near { format!(" {ops}") } else if c["desc"] == true && method == "btree" { " DESC".into() } else { String::new() })) }).collect::<Result<_>>()?;
    if columns.is_empty() || columns.len() > 8 { return Err(Error::invalid("An index is on 1 to 8 columns.")); }
    let mut only = Vec::new();
    for w in i["where"].as_array().into_iter().flatten() {
        let column = text(w, "column");
        check_name(column)?;
        only.push(match text(w, "op") { "is_null" => format!("{} IS NULL", ident(column)), "not_null" => format!("{} IS NOT NULL", ident(column)), op @ ("=" | "!=" | "<" | "<=" | ">" | ">=") => format!("{} {op} {}", ident(column), literal(&w["value"])), op => return Err(Error::invalid(format!("An index cannot compare with \"{op}\"."))) });
    }
    let mut shape = format!("{}USING {method} ({})", "", columns.join(", "));
    if !only.is_empty() { shape += &format!(" WHERE {}", only.join(" AND ")); }
    let unique = i["unique"] == true && method == "btree";
    let physical = format!("{}_{}", short(&format!("pbx_{}", table.chars().take(20).collect::<String>()), name), &kernel::crypto::sha256(&format!("{unique}{shape}"))[..6]);
    let sql = format!("CREATE {}INDEX IF NOT EXISTS {} ON {} {shape}", if unique { "UNIQUE " } else { "" }, ident(&physical), table_name(table));
    Ok((physical, sql))
}

/// A column that points at another table of the project, when their types meet.
fn link(catalog: &Catalog, d: &Value, r: &Value) -> Option<(String, String)> {
    if r["type"] != "belongs_to" { return None; }
    let (column, to) = (text(r, "field"), text(r, "resource"));
    let there = if to == text(d, "name") { stored(&json!({"type": text(d, "id_type")})).ok()? } else { let t = catalog.tables.get(to)?; t.column(t.primary_key.as_deref()?)?.ty.clone() };
    let key = if to == text(d, "name") { text(d, "primary_key").to_owned() } else { catalog.tables[to].primary_key.clone()? };
    let f = field(d, column)?;
    if stored(f).ok()? != there { return None; }
    let then = if required(f) { "NO ACTION" } else { "SET NULL" };
    Some((column.into(), format!("FOREIGN KEY ({}) REFERENCES {} ({}) ON DELETE {then}", ident(column), table_name(to), ident(&key))))
}
fn link_name(column: &str) -> String { ident(&format!("pb_link_{}", column.chars().take(50).collect::<String>())) }
const TOUCH: &str = "pb_touch";
fn touch(table: &str) -> String { format!("CREATE OR REPLACE TRIGGER {TOUCH} BEFORE UPDATE ON {} FOR EACH ROW EXECUTE FUNCTION studio.touch()", table_name(table)) }

pub fn create(catalog: &Catalog, d: &Value) -> Result<Vec<Change>> {
    let name = text(d, "name");
    let t = table_name(name);
    let key = ident(text(d, "primary_key"));
    let mut parts = vec![match text(d, "id_type") { "uuid" => format!("{key} uuid PRIMARY KEY DEFAULT gen_random_uuid()"), "integer" => format!("{key} bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY"), _ => format!("{key} text PRIMARY KEY DEFAULT studio.ulid()") }];
    for f in fields(d) { parts.push(column_sql(f)?); }
    let times = d["timestamps"] == true;
    if times { parts.extend(TIMES.map(|n| format!("{n} timestamp with time zone NOT NULL DEFAULT now()"))); }
    let mut up = vec![format!("CREATE TABLE {t} ({})", parts.join(", "))];
    if times { up.push(touch(name)); }
    for r in d["relations"].as_array().into_iter().flatten() { if let Some((column, sql)) = link(catalog, d, r) { up.push(format!("ALTER TABLE {t} ADD CONSTRAINT {} {sql}", link_name(&column))); } }
    let mut all = vec![Change::new("create_table", None, format!("Create table {name}"), up, vec![format!("DROP TABLE {t}")])];
    all.extend(indexes(catalog, None, d)?);
    Ok(all)
}
/// Single-column indexes fields ask for, and those a relation needs.
fn wanted(d: &Value) -> Vec<&str> {
    let linked: HashSet<&str> = d["relations"].as_array().into_iter().flatten().filter(|r| r["type"] == "belongs_to").map(|r| text(r, "field")).collect();
    fields(d).iter().filter(|f| f["unique"] != true && (f["indexed"] == true || linked.contains(text(f, "name")) || d["owner_field"] == f["name"])).map(|f| text(f, "name")).collect()
}
fn indexes(_: &Catalog, old: Option<&Value>, d: &Value) -> Result<Vec<Change>> {
    let name = text(d, "name");
    let mut all = Vec::new();
    let (before, after) = (old.map(wanted).unwrap_or_default(), wanted(d));
    let one = |column: &str| (format!("CREATE INDEX IF NOT EXISTS {} ON {} ({})", ident(&field_index(name, column)), table_name(name), ident(column)), format!("DROP INDEX IF EXISTS public.{}", ident(&field_index(name, column))));
    for column in after.iter().filter(|c| !before.contains(c)) { let (make, drop) = one(column); all.push(Change::new("add_index", Some(column), format!("Add index on {column}"), vec![make], vec![drop])); }
    for column in before.iter().filter(|c| !after.contains(c) && field(d, c).is_some()) { let (make, drop) = one(column); all.push(Change::new("drop_index", Some(column), format!("Drop the index on {column}"), vec![drop], vec![make])); }
    let list = |d: Option<&Value>| -> Result<Vec<(String, String, String)>> { d.and_then(|d| d["indexes"].as_array()).into_iter().flatten().map(|i| declared(name, i).map(|(p, sql)| (text(i, "name").to_owned(), p, sql))).collect() };
    let (before, after) = (list(old)?, list(Some(d))?);
    let gone = |p: &str| format!("DROP INDEX IF EXISTS public.{}", ident(p));
    for (n, p, sql) in &after {
        if before.iter().any(|b| b.1 == *p) { continue; }
        let was = before.iter().find(|b| b.0 == *n);
        let mut c = Change::new(if was.is_some() { "replace_index" } else { "add_index" }, None, format!("{} index {n}", if was.is_some() { "Rebuild" } else { "Add" }), was.map(|w| gone(&w.1)).into_iter().chain([sql.clone()]).collect(), [gone(p)].into_iter().chain(was.map(|w| w.2.clone())).collect());
        c.index = Some(n.clone());
        all.push(c);
    }
    for (n, p, sql) in &before { if !after.iter().any(|a| a.0 == *n) { let mut c = Change::new("drop_index", None, format!("Drop index {n}"), vec![gone(p)], vec![sql.clone()]); c.index = Some(n.clone()); all.push(c); } }
    Ok(all)
}

/// What makes a table that is `old` into `new`. `tag` names what is put aside.
pub fn plan(catalog: &Catalog, table: &Table, old: &Value, new: &Value, tag: &str) -> Result<Vec<Change>> {
    let name = text(new, "name");
    let t = table_name(name);
    let a = format!("ALTER TABLE {t}");
    let key = ident(text(old, "primary_key"));
    if old["primary_key"] != new["primary_key"] || old["id_type"] != new["id_type"] { return Err(Error::invalid("A table keeps the id it was made with.")); }
    let mut all = Vec::new();
    let mut gone: Vec<&str> = fields(old).iter().map(|f| text(f, "name")).filter(|n| field(new, n).is_none()).collect();
    let added: Vec<&Value> = fields(new).iter().filter(|f| field(old, text(f, "name")).is_none()).collect();
    let mut old = old.clone();
    let mut parks = 0;
    let mut park = |column: &str| { parks += 1; let kept = format!("parked.{}", ident(&format!("{tag}_{parks}"))); (kept.clone(), format!("CREATE TABLE {kept} AS SELECT {key} AS id, {} AS value FROM {t} WHERE {} IS NOT NULL", ident(column), ident(column))) };
    for f in added {
        let n = text(f, "name");
        // one column gone and one like it come: it got another name
        let alike: Vec<&str> = gone.iter().filter(|g| field(&old, g).is_some_and(|o| stored(o).ok() == stored(f).ok() && o["type"] == f["type"])).copied().collect();
        let rivals = fields(new).iter().filter(|x| field(&old, text(x, "name")).is_none() && stored(x).ok() == stored(f).ok() && x["type"] == f["type"]).count();
        if alike.len() == 1 && rivals == 1 {
            let was = alike[0].to_owned();
            gone.retain(|g| *g != was);
            all.push(Change::new("rename_column", Some(n), format!("Rename {was} to {n}"), vec![format!("{a} RENAME COLUMN {} TO {}", ident(&was), ident(n))], vec![format!("{a} RENAME COLUMN {} TO {}", ident(n), ident(&was))]));
            let had = rule(field(&old, &was).unwrap_or(&Value::Null)).is_some();
            if had { let (x, y) = (rule_name(&was), rule_name(n)); if x != y { all.last_mut().expect("just put there").up.push(format!("{a} RENAME CONSTRAINT {x} TO {y}")); all.last_mut().expect("just put there").down.insert(0, format!("{a} RENAME CONSTRAINT {y} TO {x}")); } }
            for list in ["fields", "relations"] { for x in old[list].as_array_mut().into_iter().flatten() { let at = if list == "fields" { "name" } else { "field" }; if x[at] == was.as_str() { x[at] = json!(n); } } }
        } else {
            if required(f) && f.get("default").is_none_or(Value::is_null) && table.rows > 0 { return Err(Error::invalid(format!("{n} is required, but the rows there are have no value for it. Give it a default, or make it optional."))); }
            all.push(Change::new("add_column", Some(n), format!("Add column {n}"), vec![format!("{a} ADD COLUMN {}", column_sql(f)?)], vec![format!("{a} DROP COLUMN {}", ident(n))]));
        }
    }
    let gone: Vec<String> = gone.into_iter().map(str::to_owned).collect();
    for n in &gone {
        let f = field(&old, n).cloned().unwrap_or_default();
        let (kept, copy) = park(n);
        let mut c = Change::new("drop_column", Some(n), format!("Remove column {n} and what is in it"), vec![copy, format!("{a} DROP COLUMN {}", ident(n))],
            vec![format!("{a} ADD COLUMN {} {}", ident(n), stored(&f)?), format!("UPDATE {t} SET {} = k.value FROM {kept} k WHERE k.id = {t}.{key}", ident(n)), format!("DROP TABLE {kept}")]);
        (c.safe, c.parked) = (false, Some(kept));
        // the rest of what it was comes back too
        if let Some(d) = default_sql(&f)? { c.down.push(format!("{a} ALTER COLUMN {} SET DEFAULT {d}", ident(n))); }
        if required(&f) { c.down.push(format!("{a} ALTER COLUMN {} SET NOT NULL", ident(n))); }
        if f["unique"] == true { c.down.push(format!("{a} ADD UNIQUE ({})", ident(n))); }
        if let Some(rule) = rule(&f) { c.down.push(format!("{a} ADD CONSTRAINT {} CHECK ({rule}) NOT VALID", rule_name(n))); }
        all.push(c);
    }
    for f in fields(new) {
        let n = text(f, "name");
        let Some(o) = field(&old, n) else { continue };
        let c = ident(n);
        let (was, now) = (stored(o)?, stored(f)?);
        let (rule_was, rule_now) = (rule(o), rule(f));
        let (mut up, mut down, mut said) = (Vec::new(), Vec::new(), Vec::new());
        let retyped = was != now;
        if rule_was.is_some() && (rule_was != rule_now || retyped) { up.push(format!("{a} DROP CONSTRAINT IF EXISTS {}", rule_name(n))); }
        if retyped {
            let wider = matches!((was.strip_prefix("character varying("), now.strip_prefix("character varying(")), (Some(x), Some(y)) if x.trim_end_matches(')').parse::<i64>().ok() <= y.trim_end_matches(')').parse::<i64>().ok()) || was.starts_with("character varying") && now == "text";
            let (kept, copy) = park(n);
            if !wider { up.push(copy); }
            up.push(format!("{a} ALTER COLUMN {c} DROP DEFAULT"));
            let cast = if now == "jsonb" && !was.starts_with("json") { format!("to_jsonb({c})") } else if was == "jsonb" { format!("({c} #>> '{{}}')::{now}") } else { format!("{c}::text::{now}") };
            up.push(format!("{a} ALTER COLUMN {c} TYPE {now} USING {cast}"));
            let mut ch = Change::new("retype_column", Some(n), format!("Change the type of {n} from {} to {}", o["type"].as_str().unwrap_or("string"), f["type"].as_str().unwrap_or("string")), std::mem::take(&mut up), vec![]);
            if o["type"] == f["type"] { ch.detail = format!("Change the size of {n}"); }
            ch.safe = wider;
            if let Some(d) = default_sql(f)? { ch.up.push(format!("{a} ALTER COLUMN {c} SET DEFAULT {d}")); }
            if let Some(rule) = &rule_now { ch.up.push(format!("{a} ADD CONSTRAINT {} CHECK ({rule}) NOT VALID", rule_name(n))); }
            ch.down = vec![format!("{a} DROP CONSTRAINT IF EXISTS {}", rule_name(n)), format!("{a} ALTER COLUMN {c} DROP DEFAULT")];
            if wider { ch.down.push(format!("{a} ALTER COLUMN {c} TYPE {was} USING {c}::text::{was}")); }
            else { ch.down.extend([format!("{a} ALTER COLUMN {c} DROP NOT NULL"), format!("{a} ALTER COLUMN {c} TYPE {was} USING NULL"), format!("UPDATE {t} SET {c} = k.value FROM {kept} k WHERE k.id = {t}.{key}"), format!("DROP TABLE {kept}")]); ch.parked = Some(kept); if required(o) { ch.down.push(format!("{a} ALTER COLUMN {c} SET NOT NULL")); } }
            if let Some(d) = default_sql(o)? { ch.down.push(format!("{a} ALTER COLUMN {c} SET DEFAULT {d}")); }
            if let Some(rule) = &rule_was { ch.down.push(format!("{a} ADD CONSTRAINT {} CHECK ({rule}) NOT VALID", rule_name(n))); }
            all.push(ch);
        } else {
            if rule_was != rule_now {
                if let Some(rule) = &rule_now { up.push(format!("{a} ADD CONSTRAINT {} CHECK ({rule}) NOT VALID", rule_name(n))); }
                down.push(format!("{a} DROP CONSTRAINT IF EXISTS {}", rule_name(n)));
                if let Some(rule) = &rule_was { down.push(format!("{a} ADD CONSTRAINT {} CHECK ({rule}) NOT VALID", rule_name(n))); }
                said.push("its rules");
            }
            let set = |d: Option<String>| match d { Some(d) => format!("{a} ALTER COLUMN {c} SET DEFAULT {d}"), None => format!("{a} ALTER COLUMN {c} DROP DEFAULT") };
            let (d_was, d_now) = (default_sql(o)?, default_sql(f)?);
            if d_was != d_now { up.push(set(d_now.clone())); down.push(set(d_was)); said.push("its default"); }
        }
        if required(o) != required(f) {
            if required(f) { if let Some(d) = default_sql(f)? { up.push(format!("UPDATE {t} SET {c} = {d} WHERE {c} IS NULL")); } }
            let set = |yes: bool| format!("{a} ALTER COLUMN {c} {} NOT NULL", if yes { "SET" } else { "DROP" });
            up.push(set(required(f)));
            down.push(set(required(o)));
            said.push(if required(f) { "required now" } else { "optional now" });
        }
        if (o["unique"] == true) != (f["unique"] == true) {
            let index = ident(&short(&format!("ux_{name}"), n));
            let (make, drop) = (format!("{a} ADD CONSTRAINT {index} UNIQUE ({c})"), format!("DO $pb$ DECLARE one text; BEGIN FOR one IN SELECT k.conname FROM pg_constraint k JOIN pg_attribute x ON x.attrelid = k.conrelid AND k.conkey = ARRAY[x.attnum] WHERE k.conrelid = {}::regclass AND k.contype = 'u' AND x.attname = {} LOOP EXECUTE format('ALTER TABLE {} DROP CONSTRAINT %I', one); END LOOP; END $pb$", literal(&json!(t)), literal(&json!(n)), t.replace('%', "%%").replace('\'', "''")));
            if f["unique"] == true { up.push(make); down.push(drop); said.push("unique now"); } else { up.push(drop); down.push(make); said.push("no longer unique"); }
        }
        if !up.is_empty() { all.push(Change::new("change_column", Some(n), format!("Change {n}: {}", said.join(", ")), up, down)); }
    }
    let links = |d: &Value| -> Vec<(String, String)> { d["relations"].as_array().into_iter().flatten().filter_map(|r| link(catalog, d, r)).collect() };
    let (before, after) = (links(&old), links(new));
    for (column, sql) in &after {
        if before.iter().any(|b| b == &(column.clone(), sql.clone())) { continue; }
        let (make, drop) = (format!("{a} ADD CONSTRAINT {} {sql}", link_name(column)), format!("{a} DROP CONSTRAINT IF EXISTS {}", link_name(column)));
        all.push(Change::new("change_column", Some(column), format!("Link {column}"), vec![drop.clone(), make], vec![drop]));
    }
    for (column, sql) in &before { if field(new, column).is_some() && !after.iter().any(|x| x.0 == *column) { all.push(Change::new("change_column", Some(column), format!("Unlink {column}"), vec![format!("{a} DROP CONSTRAINT IF EXISTS {}", link_name(column))], vec![format!("{a} ADD CONSTRAINT {} {sql}", link_name(column))])); } }
    let has = |n: &str| table.column(n).is_some();
    if new["timestamps"] == true && old["timestamps"] != true {
        let missing: Vec<&str> = TIMES.into_iter().filter(|n| !has(n)).collect();
        if !missing.is_empty() { let mut up: Vec<String> = missing.iter().map(|n| format!("{a} ADD COLUMN {n} timestamp with time zone NOT NULL DEFAULT now()")).collect(); up.push(touch(name)); all.push(Change::new("add_column", Some("created_at"), "Keep when a row was made and changed".into(), up, [format!("DROP TRIGGER IF EXISTS {TOUCH} ON {t}")].into_iter().chain(missing.iter().map(|n| format!("{a} DROP COLUMN {n}"))).collect())); }
    }
    all.extend(indexes(catalog, Some(&old), new)?);
    Ok(all)
}
