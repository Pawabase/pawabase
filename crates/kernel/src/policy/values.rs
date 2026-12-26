//! How two values compare. The SQL a policy becomes follows the same rules, so a change here is a
//! change there.

use std::cmp::Ordering;

use chrono::{DateTime, NaiveDate, NaiveDateTime, Utc};
use regex::Regex;
use serde_json::{Value, json};

use super::Op;

/// Whether `left op right` holds.
///
/// `written_null` says that a null is written in the policy itself: only then does nothing equal
/// nothing.
pub(super) fn compare(op: Op, left: &Value, right: &Value, written_null: bool) -> bool {
    match op {
        Op::Eq => {
            if left.is_null() && right.is_null() {
                written_null
            } else {
                equal(left, right)
            }
        }
        Op::Ne => !equal(left, right),
        Op::Gt => order(left, right).is_some_and(Ordering::is_gt),
        Op::Gte => order(left, right).is_some_and(Ordering::is_ge),
        Op::Lt => order(left, right).is_some_and(Ordering::is_lt),
        Op::Lte => order(left, right).is_some_and(Ordering::is_le),
        Op::In => {
            if left.is_null() {
                written_null
            } else {
                right
                    .as_array()
                    .is_some_and(|list| list.iter().any(|value| equal(left, value)))
            }
        }
        Op::Contains => match left {
            _ if right.is_null() => false,
            Value::Array(list) => list.iter().any(|value| equal(value, right)),
            Value::String(_) | Value::Number(_) => {
                both_plain(left, right).is_some_and(|(whole, part)| whole.contains(&part))
            }
            _ => false,
        },
        Op::StartsWith => {
            both_plain(left, right).is_some_and(|(whole, part)| whole.starts_with(&part))
        }
        Op::EndsWith => both_plain(left, right).is_some_and(|(whole, part)| whole.ends_with(&part)),
        Op::Matches => {
            let pattern = right.as_str().and_then(|pattern| Regex::new(pattern).ok());
            matches!(
                (plain(left), pattern),
                (Some(text), Some(pattern)) if pattern.is_match(&text)
            )
        }
        Op::Grants => match (left.as_array(), plain(right)) {
            (Some(held), Some(wanted)) => held
                .iter()
                .filter_map(Value::as_str)
                .any(|one| grants(one, &wanted)),
            _ => false,
        },
    }
}

/// Which comes first, or `None` when the two have no order between them.
fn order(left: &Value, right: &Value) -> Option<Ordering> {
    match (left, right) {
        (Value::Number(left), Value::Number(right)) => match (left.as_i64(), right.as_i64()) {
            (Some(left), Some(right)) => Some(left.cmp(&right)),
            _ => left.as_f64()?.partial_cmp(&right.as_f64()?),
        },
        // Two times are compared as times, and a time with a day as from that day's beginning. A
        // time and any other text have no order.
        (Value::String(left), Value::String(right)) => match (moment(left), moment(right)) {
            (Some(left), Some(right)) => Some(left.cmp(&right)),
            (Some(left), None) => Some(left.cmp(&time(right)?)),
            (None, Some(right)) => Some(time(left)?.cmp(&right)),
            (None, None) => Some(left.cmp(right)),
        },
        _ => None,
    }
}

/// Equality. A number and its text are the same thing: ids are numbers in a table and text in a
/// token. So are two ways of writing one moment.
fn equal(left: &Value, right: &Value) -> bool {
    match (left, right) {
        (Value::Number(left), Value::Number(right)) => {
            left == right || left.as_f64() == right.as_f64()
        }
        (Value::Number(number), Value::String(text))
        | (Value::String(text), Value::Number(number)) => number.to_string() == *text,
        (Value::String(left), Value::String(right)) => {
            left == right
                || matches!(
                    (moment(left), moment(right)),
                    (Some(left), Some(right)) if left == right
                )
        }
        _ => left == right,
    }
}

/// Whether there is something in it.
pub(super) fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(yes) => *yes,
        Value::Number(number) => number.as_f64() != Some(0.0),
        Value::String(text) => !text.is_empty(),
        Value::Array(list) => !list.is_empty(),
        Value::Object(map) => !map.is_empty(),
    }
}

/// A value as text, for conditions about text. Postgres cannot hold a zero byte, so what has one
/// never matches.
pub(super) fn plain(value: &Value) -> Option<String> {
    match value {
        Value::String(text) => Some(text.clone()),
        Value::Number(number) => Some(number.to_string()),
        _ => None,
    }
    .filter(|text| !text.contains('\0'))
}

fn both_plain(left: &Value, right: &Value) -> Option<(String, String)> {
    Some((plain(left)?, plain(right)?))
}

/// A day or a time, as people write them.
pub(super) fn time(text: &str) -> Option<DateTime<Utc>> {
    if let Ok(time) = DateTime::parse_from_rfc3339(text) {
        return Some(time.to_utc());
    }
    if let Ok(time) = NaiveDateTime::parse_from_str(text, "%Y-%m-%dT%H:%M:%S%.f") {
        return Some(time.and_utc());
    }
    NaiveDate::parse_from_str(text, "%Y-%m-%d")
        .ok()?
        .and_hms_opt(0, 0, 0)
        .map(|time| time.and_utc())
}

/// Only a full time: a date by itself could be any text.
pub(super) fn moment(text: &str) -> Option<DateTime<Utc>> {
    if text.len() >= 19 && text.as_bytes().get(10) == Some(&b'T') {
        time(text)
    } else {
        None
    }
}

/// How a value may stand in JSON: a whole number also as its text, and the other way round.
pub(super) fn json_forms(value: &Value) -> Vec<String> {
    let mut forms = vec![value.to_string()];
    match value {
        Value::Number(number) if number.is_i64() => {
            forms.push(json!(number.to_string()).to_string());
        }
        Value::String(text)
            if text
                .parse::<i64>()
                .is_ok_and(|number| number.to_string() == *text) =>
        {
            forms.push(text.clone());
        }
        _ => {}
    }
    forms
}

/// Whether a held permission covers the one wanted: `posts:*` covers `posts:delete`.
///
/// `?` stands for one character, but only in a permission that has a `*` too. [`like`] says the
/// same to Postgres.
pub fn grants(held: &str, wanted: &str) -> bool {
    if held == wanted || held == "*" {
        return true;
    }
    if !held.contains('*') {
        return false;
    }
    let mut pattern = String::from("(?s)^");
    for character in held.chars() {
        match character {
            '*' => pattern.push_str(".*"),
            '?' => pattern.push('.'),
            other => pattern.push_str(&regex::escape(&other.to_string())),
        }
    }
    pattern.push('$');
    Regex::new(&pattern).is_ok_and(|pattern| pattern.is_match(wanted))
}

/// A held permission (`posts:*`) as a LIKE pattern.
pub(super) fn like(held: &str) -> String {
    let mut pattern = String::new();
    let wild = held.contains('*');
    for character in held.chars() {
        match character {
            '*' => pattern.push('%'),
            '?' if wild => pattern.push('_'),
            '%' | '_' | '\\' => {
                pattern.push('\\');
                pattern.push(character);
            }
            other => pattern.push(other),
        }
    }
    pattern
}
