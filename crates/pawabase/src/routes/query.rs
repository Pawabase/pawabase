//! Reading what comes after the `?` of an address.

use std::collections::HashMap;

use axum::extract::Query;

/// Everything after the `?`, by name.
pub type Asked = Query<HashMap<String, String>>;

/// What was asked for under `name`. An empty value counts as not asked.
pub fn word<'a>(query: &'a HashMap<String, String>, name: &str) -> Option<&'a str> {
    query
        .get(name)
        .map(String::as_str)
        .filter(|value| !value.is_empty())
}

/// The number asked for under `name`, from 1 to `most`; `or` when there is none, or it is no number.
pub fn number(query: &HashMap<String, String>, name: &str, or: i64, most: i64) -> i64 {
    word(query, name)
        .and_then(|value| value.parse().ok())
        .unwrap_or(or)
        .clamp(1, most)
}
