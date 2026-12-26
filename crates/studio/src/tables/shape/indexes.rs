//! Indexes: those a field or a relation asks for, and those that were declared by themselves.

use std::collections::HashSet;

use kernel::policy::ident;
use kernel::{Error, Result};
use serde_json::Value;

use crate::request::text;
use crate::tables::shape::complete::field;
use crate::tables::shape::types::literal;
use crate::tables::shape::{Change, check_name, fields, table_name};

/// A name Postgres takes whole: a longer one is cut, and a part of its checksum keeps two that begin alike apart.
pub fn short(table: &str, rest: &str) -> String {
    let full = format!("{table}_{rest}");
    if full.len() <= 55 {
        full
    } else {
        format!(
            "{}_{}",
            full.chars().take(46).collect::<String>(),
            &kernel::crypto::sha256(&full)[..8]
        )
    }
}

/// What the index of one column is called.
fn field_index(table: &str, column: &str) -> String {
    short(&format!("ix_{table}"), column)
}
/// An index that was declared: its name in the database, which changes when anything about it does, and the SQL.
pub fn declared(table: &str, index: &Value) -> Result<(String, String)> {
    let name = text(index, "name");
    if !(name.len() <= 30
        && name.starts_with(|c: char| c.is_ascii_lowercase())
        && name
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_'))
    {
        return Err(Error::invalid(
            "An index's name is small letters, digits and _, up to 30.",
        ));
    }
    let method = index["method"].as_str().unwrap_or("btree");
    if !["btree", "hash", "brin", "gin", "hnsw", "ivfflat"].contains(&method) {
        return Err(Error::invalid(format!(
            "There is no index called {method}."
        )));
    }
    let near = ["hnsw", "ivfflat"].contains(&method);
    let ops = match index["metric"].as_str().unwrap_or("cosine") {
        "l2" => "vector_l2_ops",
        "ip" => "vector_ip_ops",
        _ => "vector_cosine_ops",
    };
    let columns: Vec<String> = index["columns"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|c| {
            let n = c.as_str().unwrap_or_else(|| text(c, "name"));
            check_name(n)?;
            Ok(format!(
                "{}{}",
                ident(n),
                if near {
                    format!(" {ops}")
                } else if c["desc"] == true && method == "btree" {
                    " DESC".into()
                } else {
                    String::new()
                }
            ))
        })
        .collect::<Result<_>>()?;
    if columns.is_empty() || columns.len() > 8 {
        return Err(Error::invalid("An index is on 1 to 8 columns."));
    }
    let mut only = Vec::new();
    for condition in index["where"].as_array().into_iter().flatten() {
        let column = text(condition, "column");
        check_name(column)?;
        only.push(match text(condition, "op") {
            "is_null" => format!("{} IS NULL", ident(column)),
            "not_null" => format!("{} IS NOT NULL", ident(column)),
            op @ ("=" | "!=" | "<" | "<=" | ">" | ">=") => {
                format!("{} {op} {}", ident(column), literal(&condition["value"]))
            }
            op => {
                return Err(Error::invalid(format!(
                    "An index cannot compare with \"{op}\"."
                )));
            }
        });
    }
    let mut shape = format!("USING {method} ({})", columns.join(", "));
    if !only.is_empty() {
        shape += &format!(" WHERE {}", only.join(" AND "));
    }
    let unique = index["unique"] == true && method == "btree";
    let physical = format!(
        "{}_{}",
        short(
            &format!("pbx_{}", table.chars().take(20).collect::<String>()),
            name
        ),
        &kernel::crypto::sha256(&format!("{unique}{shape}"))[..6]
    );
    let sql = format!(
        "CREATE {}INDEX IF NOT EXISTS {} ON {} {shape}",
        if unique { "UNIQUE " } else { "" },
        ident(&physical),
        table_name(table)
    );
    Ok((physical, sql))
}

/// Single-column indexes fields ask for, and those a relation needs.
fn wanted(definition: &Value) -> Vec<&str> {
    let linked: HashSet<&str> = definition["relations"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|relation| relation["type"] == "belongs_to")
        .map(|relation| text(relation, "field"))
        .collect();
    fields(definition)
        .iter()
        .filter(|field| {
            field["unique"] != true
                && (field["indexed"] == true
                    || linked.contains(text(field, "name"))
                    || definition["owner_field"] == field["name"])
        })
        .map(|field| text(field, "name"))
        .collect()
}

/// The steps from the indexes of `old` to those of a definition. Without `old` the table is new.
///
/// A declared index is known by a name that says what it is. One that has the same name in both has not changed; one that was declared differently has another
/// name in the database, so the old one is dropped and the new one made in one step.
pub fn indexes(old: Option<&Value>, definition: &Value) -> Result<Vec<Change>> {
    let name = text(definition, "name");
    let mut all = Vec::new();
    let (before, after) = (old.map(wanted).unwrap_or_default(), wanted(definition));
    let one = |column: &str| {
        (
            format!(
                "CREATE INDEX IF NOT EXISTS {} ON {} ({})",
                ident(&field_index(name, column)),
                table_name(name),
                ident(column)
            ),
            format!(
                "DROP INDEX IF EXISTS public.{}",
                ident(&field_index(name, column))
            ),
        )
    };
    for column in after.iter().filter(|c| !before.contains(c)) {
        let (make, drop) = one(column);
        all.push(Change::new(
            "add_index",
            Some(column),
            format!("Add index on {column}"),
            vec![make],
            vec![drop],
        ));
    }
    for column in before
        .iter()
        .filter(|c| !after.contains(c) && field(definition, c).is_some())
    {
        let (make, drop) = one(column);
        all.push(Change::new(
            "drop_index",
            Some(column),
            format!("Drop the index on {column}"),
            vec![drop],
            vec![make],
        ));
    }
    let list = |definition: Option<&Value>| -> Result<Vec<(String, String, String)>> {
        definition
            .and_then(|definition| definition["indexes"].as_array())
            .into_iter()
            .flatten()
            .map(|index| {
                declared(name, index)
                    .map(|(physical, sql)| (text(index, "name").to_owned(), physical, sql))
            })
            .collect()
    };
    let (before, after) = (list(old)?, list(Some(definition))?);
    let gone = |physical: &str| format!("DROP INDEX IF EXISTS public.{}", ident(physical));
    for (n, physical, sql) in &after {
        if before.iter().any(|b| b.1 == *physical) {
            continue;
        }
        let was = before.iter().find(|b| b.0 == *n);
        let mut change = Change::new(
            if was.is_some() {
                "replace_index"
            } else {
                "add_index"
            },
            None,
            format!(
                "{} index {n}",
                if was.is_some() { "Rebuild" } else { "Add" }
            ),
            was.map(|before| gone(&before.1))
                .into_iter()
                .chain([sql.clone()])
                .collect(),
            [gone(physical)]
                .into_iter()
                .chain(was.map(|before| before.2.clone()))
                .collect(),
        );
        change.index = Some(n.clone());
        all.push(change);
    }
    for (n, physical, sql) in &before {
        if !after.iter().any(|a| a.0 == *n) {
            let mut change = Change::new(
                "drop_index",
                None,
                format!("Drop index {n}"),
                vec![gone(physical)],
                vec![sql.clone()],
            );
            change.index = Some(n.clone());
            all.push(change);
        }
    }
    Ok(all)
}
