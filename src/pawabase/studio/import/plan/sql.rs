//! The tables written down for this database.
//!
//! They keep their names, types and ids. What cannot come along is left out and said: a default
//! that calls a function of the other project, or a link to a table that is not moved.

use std::collections::{HashMap, HashSet};

use serde_json::{Map, Value, json};

use super::{
    Finding, Plan, Step, Table,
    shape::{Column, Constraint, Own, Shape},
};
use crate::engine::policy::ident;
use crate::studio::import::rules::{Found, Place, Rule, rule};

const NEW_ID: &str = "gen_random_uuid()";

fn step(sql: String, about: &str, needed: bool) -> Step {
    Step { sql, about: about.into(), needed, unless: None }
}

fn text(value: &str) -> String {
    format!("'{}'", value.replace('\'', "''"))
}

fn listed(names: &[String]) -> String {
    names.iter().map(|name| ident(name)).collect::<Vec<_>>().join(", ")
}

/// Every table, its policies, and what comes after the rows.
pub fn write(plan: &mut Plan, shapes: Vec<Shape>, found: &mut Found) {
    let names = names(&shapes);
    let mut types = HashSet::new();
    for shape in &shapes {
        for own in shape.columns.iter().filter_map(|column| column.own.as_ref()) {
            if types.insert(own.written.clone()) {
                make_type(plan, own);
            }
        }
    }
    let mut made: Vec<(Table, Vec<i64>)> = Vec::new();
    for shape in &shapes {
        let table = table(plan, shape, &names, found);
        let links = shape.rules.iter().filter_map(|rule| rule.to).filter(|to| *to != shape.oid);
        made.push((table, links.collect()));
    }
    plan.tables = in_order(made, &shapes);
}

/// What each table is called here: its own name, unless two schemas have the same.
fn names(shapes: &[Shape]) -> HashMap<i64, String> {
    let mut taken = HashSet::new();
    let mut names = HashMap::new();
    // `public` keeps its names
    let (ours, others): (Vec<_>, Vec<_>) = shapes.iter().partition(|s| s.schema == "public");
    for shape in ours.into_iter().chain(others) {
        let mut name = shape.name.clone();
        if !taken.insert(name.clone()) {
            name = format!("{}_{}", shape.schema, shape.name).chars().take(63).collect();
            taken.insert(name.clone());
        }
        names.insert(shape.oid, name);
    }
    names
}

/// Tables that others link to come first, so that a second run finds them.
fn in_order(mut waiting: Vec<(Table, Vec<i64>)>, shapes: &[Shape]) -> Vec<Table> {
    let oid: HashMap<String, i64> =
        shapes.iter().map(|s| (format!("{}.{}", s.schema, s.name), s.oid)).collect();
    let mut open: HashSet<i64> = oid.values().copied().collect();
    let mut done = Vec::new();
    while !waiting.is_empty() {
        let next = waiting
            .iter()
            .position(|(_, links)| links.iter().all(|to| !open.contains(to)))
            .unwrap_or(0);
        let (table, _) = waiting.remove(next);
        open.remove(&oid[&table.source]);
        done.push(table);
    }
    done
}

fn make_type(plan: &mut Plan, own: &Own) {
    let name = format!("public.{}", ident(&own.name));
    let unless = Some(format!("to_regtype({}) IS NOT NULL", text(&name)));
    if let Some(extension) = &own.extension {
        let sql = format!("CREATE EXTENSION IF NOT EXISTS {} SCHEMA public", ident(extension));
        plan.before.push(Step { unless, ..step(sql, &format!("extension {extension}"), true) });
    } else if own.kind == "e" {
        let words: Vec<String> = own.words.iter().map(|word| text(word)).collect();
        let sql = format!("CREATE TYPE {name} AS ENUM ({})", words.join(", "));
        plan.before.push(Step { unless, ..step(sql, &format!("type {}", own.name), true) });
    } else {
        let message = if own.kind == "d" {
            "its columns take the type it is made of; its own rules are not moved"
        } else {
            "its columns become JSON"
        };
        plan.note("info", "tables", &format!("type {}", own.name), message);
    }
}

/// The type a column has here.
fn kind(column: &Column) -> String {
    let Some(own) = &column.own else { return column.ty.clone() };
    let rest = column.ty.strip_prefix(&own.written).unwrap_or_default();
    match (own.kind.as_str(), &own.base) {
        ("d", Some(base)) if !base.contains('.') => format!("{base}{rest}"),
        ("c" | "d", _) => "jsonb".into(),
        _ => format!("public.{}{rest}", ident(&own.name)),
    }
}

/// An expression of theirs with the names it has here.
fn moved(sql: &str) -> String {
    let mut sql = sql.to_owned();
    for made in [
        "extensions.uuid_generate_v4()",
        "public.uuid_generate_v4()",
        "extensions.gen_random_uuid()",
    ] {
        sql = sql.replace(made, NEW_ID);
    }
    sql.replace("extensions.", "public.")
}

fn table(plan: &mut Plan, shape: &Shape, names: &HashMap<i64, String>, found: &mut Found) -> Table {
    let name = names[&shape.oid].clone();
    let source = format!("{}.{}", shape.schema, shape.name);
    let full = format!("public.{}", ident(&name));
    let there = |rule: &str, of: &str| format!("ADD CONSTRAINT {} {of}", ident(rule));
    let (mut lines, mut later) = (Vec::new(), Vec::new());
    let (mut counted, mut owner) = (Vec::new(), None);
    for column in &shape.columns {
        let here = ident(&column.name);
        let mut line = format!("{here} {}", kind(column));
        let usual = column.usual.as_deref().map(moved).unwrap_or_default();
        let simple = usual == NEW_ID || usual == "now()" || !usual.contains('(');
        if column.generated {
            line += &format!(" GENERATED ALWAYS AS ({usual}) STORED");
        } else if column.identity || usual.starts_with("nextval(") {
            line += " GENERATED BY DEFAULT AS IDENTITY";
            counted.push(column.name.clone());
        } else if usual.contains("auth.uid()") {
            // filled in by the server
            owner = Some(column.name.clone());
        } else if simple && !usual.is_empty() && column.own.is_none() {
            line += &format!(" DEFAULT {usual}");
        } else if !usual.is_empty() {
            let sql = format!("ALTER TABLE {full} ALTER COLUMN {here} SET DEFAULT {usual}");
            later.push(step(sql, &format!("default of {name}.{}", column.name), false));
        }
        if column.required {
            line += " NOT NULL";
        }
        lines.push(line);
    }
    let key = shape.rules.iter().find(|rule| rule.kind == "p");
    let own_key = key.filter(|key| key.columns.len() == 1);
    if let Some(key) = own_key {
        lines.push(format!("PRIMARY KEY ({})", ident(&key.columns[0])));
    } else {
        let free = |id: &&str| !shape.columns.iter().any(|column| column.name == **id);
        let id =
            ["id", "row_id", "pawabase_id"].into_iter().find(free).unwrap_or("pawabase_row_id");
        lines.insert(
            0,
            format!("{} bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY", ident(id)),
        );
        if let Some(key) = key {
            lines.push(format!("UNIQUE ({})", listed(&key.columns)));
        }
        let message = format!("a row needs one field that tells it apart, so it got \"{id}\"");
        plan.note("info", "tables", &source, message);
    }
    for rule in &shape.rules {
        match rule.kind.as_str() {
            "u" => lines.push(format!("CONSTRAINT {} {}", ident(&rule.name), rule.text)),
            "c" | "x" => {
                let sql = format!("ALTER TABLE {full} {}", there(&rule.name, &moved(&rule.text)));
                later.push(step(sql, &format!("rule {} of {name}", rule.name), false));
            }
            "f" => link(plan, shape, &full, rule, names),
            _ => {}
        }
    }
    let sql = format!("CREATE TABLE {full} (\n  {}\n)", lines.join(",\n  "));
    plan.before.push(step(sql, &format!("table {name}"), true));
    plan.before.append(&mut later);
    for index in &shape.indexes {
        // CREATE [UNIQUE] INDEX name ON [ONLY] schema.table USING …
        let Some((_, how)) = index.text.split_once(" USING ") else { continue };
        let unique = if index.unique { "UNIQUE " } else { "" };
        let sql =
            format!("CREATE {unique}INDEX {} ON {full} USING {}", ident(&index.name), moved(how));
        plan.after.push(step(sql, &format!("index {} of {name}", index.name), false));
    }
    let (rules, operations) = policies(plan, shape, &source, &mut owner, found);
    let mut settings = json!({"operations": operations});
    if let Some(owner) = owner {
        settings["owner_field"] = json!(owner);
    }
    Table {
        source,
        name,
        keys: if own_key.is_some() { "keep" } else { "new" }.into(),
        rows: shape.rows,
        parts: shape.parts.clone(),
        columns: shape.columns.iter().filter(|c| !c.generated).map(|c| c.name.clone()).collect(),
        counted,
        once: !shape.rules.iter().any(|rule| matches!(rule.kind.as_str(), "p" | "u")),
        settings,
        rules,
    }
}

/// A link to another table, which is made when the rows are in.
fn link(
    plan: &mut Plan,
    shape: &Shape,
    full: &str,
    rule: &Constraint,
    names: &HashMap<i64, String>,
) {
    let from = format!("{}.{}", shape.schema, shape.name);
    let Some(to) = rule.to.and_then(|to| names.get(&to)) else {
        let target = rule.to_name.as_deref().unwrap_or("another table");
        let (level, message) = if target == "auth.users" {
            (
                "info",
                format!(
                    "{} still holds people's ids, without a link to them",
                    rule.columns.join(", ")
                ),
            )
        } else {
            ("review", format!("its link to {target} is left out: that table is not moved"))
        };
        return plan.note(level, "tables", &from, message);
    };
    let then = |letter: &str| match letter {
        "c" => " CASCADE",
        "n" => " SET NULL",
        "d" => " SET DEFAULT",
        "r" => " RESTRICT",
        _ => " NO ACTION",
    };
    let sql = format!(
        "ALTER TABLE {full} ADD CONSTRAINT {} FOREIGN KEY ({}) REFERENCES public.{} ({}) \
            ON DELETE{} ON UPDATE{}",
        ident(&rule.name),
        listed(&rule.columns),
        ident(to),
        listed(&rule.to_columns),
        then(&rule.on_delete),
        then(&rule.on_update),
    );
    let about = format!("link {} of {}", rule.name, names[&shape.oid]);
    plan.after.push(step(sql, &about, false));
}

/// Who may do what, for the page and as settings of the table.
fn policies(
    plan: &mut Plan,
    shape: &Shape,
    source: &str,
    owner: &mut Option<String>,
    found: &mut Found,
) -> (Map<String, Value>, Map<String, Value>) {
    let (mut shown, mut operations) = (Map::new(), Map::new());
    for (name, letter) in
        [("list", "r"), ("get", "r"), ("create", "a"), ("update", "w"), ("delete", "d")]
    {
        let mut mine = Found::default();
        let mut one = if shape.guarded {
            rule(&shape.policies, letter, Place::default(), &mut mine)
        } else {
            Rule { policy: json!(true), problems: vec![], source: "no row level security".into() }
        };
        // whoever has no right to the table at all is not asked for a policy
        let (anon, signed_in) = (shape.anon.contains(letter), shape.signed_in.contains(letter));
        one.policy = match (anon, signed_in, one.policy) {
            (true, true, policy) => policy,
            (false, false, _) | (_, _, Value::Bool(false)) => json!(false),
            (anon, _, Value::Bool(true)) => json!({"authenticated": !anon}),
            (anon, _, policy) => json!({"all": [{"authenticated": !anon}, policy]}),
        };
        if letter == "a" && owner.is_none() {
            *owner = mine.owners.first().cloned();
        }
        found.roles.append(&mut mine.roles);
        if !one.problems.is_empty() && name != "get" {
            plan.findings.push(Finding {
                level: "review".into(),
                area: "rules".into(),
                subject: format!("{source} ({name})"),
                message: format!("stricter than it was: {}", one.problems.join("; ")),
                source: Some(one.source.clone()),
            });
        }
        shown.insert(name.into(), json!({"exact": one.problems.is_empty(), "source": one.source}));
        let policy = if one.policy == true { json!("public") } else { one.policy };
        operations.insert(name.into(), policy);
    }
    if !shape.guarded && shape.anon.contains(['a', 'w', 'd']) {
        let message =
            "anyone can change this table, as in Supabase: row level security is off there";
        plan.note("review", "rules", source, message);
    }
    (shown, operations)
}
