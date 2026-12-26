//! Making a condition of each part of a search.

use std::sync::LazyLock;

use kernel::{Error, Result};
use regex::Regex;
use tokio_postgres::types::ToSql;

use crate::logs::search::Values;
use crate::logs::search::terms::Term;

/// The fields of a request, as people write them, and the column of each.
pub const OF_REQUESTS: [(&str, &str); 20] = [
    ("path", "path"),
    ("route", "route"),
    ("method", "method"),
    ("status", "status"),
    ("service", "service"),
    ("source", "service"),
    ("ip", "ip"),
    ("country", "country"),
    ("key", "key_id"),
    ("key_id", "key_id"),
    ("role", "role"),
    ("user", "user_id"),
    ("agent", "ua"),
    ("ua", "ua"),
    ("request_id", "request_id"),
    ("request", "request_id"),
    ("duration", "duration_us"),
    ("error", "error"),
    ("in", "bytes_in"),
    ("out", "bytes_out"),
];

/// The fields of a line.
pub const OF_LINES: [(&str, &str); 10] = [
    ("source", "source"),
    ("service", "source"),
    ("level", "level"),
    ("message", "message"),
    ("request_id", "request_id"),
    ("request", "request_id"),
    ("user", "user_id"),
    ("role", "role"),
    ("action", "action"),
    ("function", "fields->>'function'"),
];

/// A number, perhaps after a sign that compares.
static COMPARE: LazyLock<Option<Regex>> =
    LazyLock::new(|| Regex::new(r"^(>=|<=|>|<)?(-?\d+(?:\.\d+)?)$").ok());

/// A value for `ILIKE`: a star stands for anything, and everything else for itself.
fn like(text: &str) -> String {
    text.replace('\\', "\\\\")
        .replace('%', "\\%")
        .replace('_', "\\_")
        .replace('*', "%")
}
/// One condition for each term. `free` is the column a word without a field is looked for in; the values are put behind those in `with`.
///
/// Numbers compare (`duration:>500`, in milliseconds), `status:5xx` is a hundred of them, a comma means any of these, and text is found anywhere in the
/// long columns but must be the whole value in the others.
pub fn clauses(
    terms: &[&Term],
    fields: &[(&str, &str)],
    free: &str,
    with: &mut Values,
) -> Result<Vec<String>> {
    let mut all = Vec::new();
    for term in terms {
        let column = match &term.name {
            None => free,
            Some(field_name) => fields
                .iter()
                .find(|(known, _)| known == field_name)
                .map(|(_, c)| *c)
                .ok_or_else(|| Error::invalid(format!("There is no field called {field_name}.")))?,
        };
        let mut arg = |value: Box<dyn ToSql + Sync + Send>| {
            with.push(value);
            format!("${}", with.len())
        };
        let value = term.value.as_str();
        let upper = matches!(column, "method" | "country");
        let shape = |value: &str| {
            if upper {
                value.to_uppercase()
            } else if column == "level" {
                value.to_lowercase()
            } else {
                value.to_owned()
            }
        };
        let clause = if matches!(column, "status" | "duration_us" | "bytes_in" | "bytes_out") {
            if column == "status"
                && value.len() == 3
                && value.ends_with("xx")
                && value.as_bytes()[0].is_ascii_digit()
            {
                let low = i32::from(value.as_bytes()[0] - b'0') * 100;
                format!("status BETWEEN {low} AND {}", low + 99)
            } else {
                let found = COMPARE
                    .as_ref()
                    .and_then(|c| c.captures(value))
                    .ok_or_else(|| {
                        Error::invalid(format!(
                            "{0} needs a number, such as {0}:>500.",
                            term.name.as_deref().unwrap_or_default()
                        ))
                    })?;
                let amount = found[2].parse::<f64>().unwrap_or(0.0)
                    * if column == "duration_us" { 1000.0 } else { 1.0 };
                format!(
                    "{column} {} {}::float8",
                    found.get(1).map_or("=", |m| m.as_str()),
                    arg(Box::new(amount))
                )
            }
        } else if column == "user_id"
            && matches!(value.to_lowercase().as_str(), "none" | "anonymous")
        {
            "user_id IS NULL".into()
        } else if column == "user_id" && fields.len() > 10 {
            let a = arg(Box::new(value.to_owned()));
            format!("(user_id = {a} OR actor = {a})")
        } else if matches!(column, "path" | "ua" | "message" | "error") {
            format!(
                "{column} ILIKE {}",
                arg(Box::new(format!("%{}%", like(value))))
            )
        } else if value.contains(',') && !value.contains('*') {
            format!(
                "{column} = ANY({}::text[])",
                arg(Box::new(
                    value
                        .split(',')
                        .map(|p| shape(p.trim()))
                        .filter(|p| !p.is_empty())
                        .collect::<Vec<_>>()
                ))
            )
        } else if value.contains('*') {
            format!("{column} ILIKE {}", arg(Box::new(like(value))))
        } else {
            format!("{column} = {}::text", arg(Box::new(shape(value))))
        };
        all.push(if term.not {
            format!("NOT coalesce({clause}, false)")
        } else {
            clause
        });
    }
    Ok(all)
}
