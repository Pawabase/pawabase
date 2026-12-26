//! Searching requests and lines: words, and `field:value`, such as `status:5xx -path:/health "not found"`.
//!
//! What somebody wrote becomes SQL in two steps: `terms` takes it apart, `clauses` makes a condition of each term. Field names are looked up in our own lists
//! and values only ever go in as parameters, so nothing of a search reaches the statement as it was written.

use chrono::{DateTime, TimeDelta, Utc};
use kernel::{Error, Result};
use tokio_postgres::types::ToSql;

use crate::logs::search::clauses::{OF_LINES, OF_REQUESTS, clauses};
use crate::logs::search::terms::terms;
use crate::request::{Asked, asked, number};

mod clauses;
mod terms;

/// The values of a statement, in the order of their `$` numbers.
pub type Values = Vec<Box<dyn ToSql + Sync + Send>>;

/// The same values, as the database client takes them.
pub fn refs(values: &Values) -> Vec<&(dyn ToSql + Sync)> {
    values.iter().map(|v| &**v as &(dyn ToSql + Sync)).collect()
}
/// Each level: its name, and what it means for a request and for a line.
pub const LEVELS: [(&str, &str, &str); 3] = [
    (
        "error",
        "status >= 500",
        "level IN ('error', 'critical', 'fatal')",
    ),
    (
        "warning",
        "status BETWEEN 400 AND 499",
        "level IN ('warning', 'warn')",
    ),
    (
        "info",
        "status < 400",
        "level NOT IN ('error', 'critical', 'fatal', 'warning', 'warn')",
    ),
];

/// What a search looks through: the requests and the lines, or only one of them, each with its condition and that one's values.
///
/// Which of the two is settled by `type:` and `show:`, by `only`, and by the fields that are named: a field only one of them has leaves the other out.
/// Every condition starts with the span of time, so no search reads the whole table.
pub fn about(
    text: &str,
    since: DateTime<Utc>,
    until: DateTime<Utc>,
    only: Option<&str>,
) -> Result<Vec<(bool, String, Values)>> {
    let (mut kind, mut level, mut show, mut rest) =
        (only.map(str::to_owned), None, Vec::new(), Vec::new());
    let all = terms(text);
    for t in &all {
        match t.name.as_deref() {
            Some("type") if !t.not => kind = Some(t.value.to_lowercase()),
            Some("level") if !t.not => level = Some(t.value.to_lowercase()),
            Some("show") if !t.not => {
                show = t
                    .value
                    .split(',')
                    .filter(|w| !w.is_empty())
                    .map(str::to_owned)
                    .collect::<Vec<_>>()
            }
            _ => rest.push(t),
        }
    }
    if kind
        .as_deref()
        .is_some_and(|k| !["request", "log", "action"].contains(&k))
    {
        return Err(Error::invalid("type is request, action or log."));
    }
    let level = match level {
        None => None,
        Some(level_name) => Some(
            LEVELS
                .iter()
                .find(|(n, _, _)| *n == level_name)
                .ok_or_else(|| Error::invalid("level is error, warning or info."))?,
        ),
    };
    let names: Vec<&str> = rest.iter().filter_map(|t| t.name.as_deref()).collect();
    if let Some(bad) = names.iter().find(|n| {
        !OF_REQUESTS.iter().any(|(f, _)| f == *n) && !OF_LINES.iter().any(|(f, _)| f == *n)
    }) {
        return Err(Error::invalid(format!("There is no field called {bad}.")));
    }
    let mut found = Vec::new();
    for requests in [true, false] {
        let fields: &[(&str, &str)] = if requests { &OF_REQUESTS } else { &OF_LINES };
        if !names.iter().all(|n| fields.iter().any(|(f, _)| f == n)) {
            continue;
        }
        if match kind.as_deref() {
            None => false,
            Some("request") => !requests,
            _ => requests,
        } {
            continue;
        }
        let sources: Vec<String> = show.iter().filter(|w| *w != "request").cloned().collect();
        // a search only one of them can answer looks there even when it is not shown
        let hidden = !show.is_empty()
            && if requests {
                !show.iter().any(|w| w == "request")
            } else {
                sources.is_empty()
            };
        let sole = names.iter().any(|n| {
            !(if requests {
                &OF_LINES[..]
            } else {
                &OF_REQUESTS[..]
            })
            .iter()
            .any(|(f, _)| f == n)
        });
        if hidden && !sole {
            continue;
        }
        let mut with: Values = vec![Box::new(since), Box::new(until)];
        let mut wheres = vec!["ts >= $1".to_owned(), "ts < $2".into()];
        if let Some((_, of_request, of_line)) = level {
            wheres.push((*if requests { of_request } else { of_line }).into());
        }
        if !requests {
            match kind.as_deref() {
                Some("log") if only.is_none() => wheres.push("action IS NULL".into()),
                Some("action") => wheres.push("action IS NOT NULL".into()),
                _ => {}
            }
        }
        if !requests && !sources.is_empty() && !hidden {
            with.push(Box::new(sources));
            wheres.push(format!("source = ANY(${}::text[])", with.len()));
        }
        wheres.extend(clauses(
            &rest,
            fields,
            if requests { "path" } else { "message" },
            &mut with,
        )?);
        found.push((requests, wheres.join(" AND "), with));
    }
    Ok(found)
}

/// The span of time a page asked for: from `since` until `until`, or the last `minutes`. A day when it says nothing.
pub fn window(query: &Asked) -> Result<(DateTime<Utc>, DateTime<Utc>)> {
    let time = |name: &str| {
        asked(query, name)
            .map(|v| {
                v.parse::<DateTime<Utc>>().map_err(|_| {
                    Error::invalid(format!("{name} is a time such as 2026-01-31T12:00:00Z."))
                })
            })
            .transpose()
    };
    let until = time("until")?.unwrap_or_else(|| Utc::now() + TimeDelta::minutes(1));
    Ok((
        time("since")?.unwrap_or_else(|| {
            until - TimeDelta::minutes(number(query, "minutes", 1440, 1, 90 * 1440))
        }),
        until,
    ))
}
