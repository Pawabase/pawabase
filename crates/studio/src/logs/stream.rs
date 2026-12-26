//! The list of what happened, newest first, and how much of it there was over time.

use std::collections::BTreeMap;

use chrono::{DateTime, Utc};
use kernel::{Error, Result};
use serde_json::{Value, json};
use tokio_postgres::types::ToSql;

use crate::client::Studio;
use crate::logs::columns::{LINE, REQUESTS, SHOWN};
use crate::logs::search::{LEVELS, about, refs, window};
use crate::logs::times::{said, slot};
use crate::request::{Asked, asked, number};

/// Where a page of the list ends: a time, which of the two tables, and an id. Together they put every entry in one order.
type Place = (DateTime<Utc>, i32, i64);

/// A page of requests and lines that fit a search. `only` keeps it to one kind.
///
/// Requests and lines are two tables with ids of their own. Each is read up to one more than the page takes, they are put in one order, and what is over says
/// that there is another page. `next` is the place the next one starts below.
pub async fn stream(studio: &Studio, query: &Asked, only: Option<&str>) -> Result<Value> {
    let (since, until) = window(query)?;
    let limit = number(query, "limit", 100, 1, 500);
    let bad = || Error::invalid("before is not a place this list gave out.");
    let before = asked(query, "before")
        .map(|b| -> Result<(DateTime<Utc>, i32, i64)> {
            let mut p = b.split('|');
            let mut next = || p.next().ok_or_else(bad);
            Ok((
                next()?.parse().map_err(|_| bad())?,
                next()?.parse().map_err(|_| bad())?,
                next()?.parse().map_err(|_| bad())?,
            ))
        })
        .transpose()?;
    let mut found: Vec<((DateTime<Utc>, i32, i64), Value)> = Vec::new();
    for (requests, mut wheres, mut with) in
        about(asked(query, "q").unwrap_or(""), since, until, only)?
    {
        let (rank, table, shown) = if requests {
            (1, REQUESTS, SHOWN)
        } else {
            (0, "control.lines", LINE)
        };
        if let Some((ts, r, id)) = before {
            let n = with.len();
            with.extend([
                Box::new(ts) as Box<dyn ToSql + Sync + Send>,
                Box::new(r),
                Box::new(id),
            ]);
            wheres += &format!(
                " AND ts <= ${0} AND (ts, {rank}, id) < (${0}::timestamptz, \
             ${1}::int, ${2}::bigint)",
                n + 1,
                n + 2,
                n + 3
            );
        }
        for r in studio
            .db()
            .await?
            .query(
                &format!(
                    "SELECT ts, id, {shown} FROM {table} x WHERE {wheres} ORDER \
             BY ts DESC, id DESC LIMIT {}",
                    limit + 1
                ),
                &refs(&with),
            )
            .await?
        {
            found.push(((r.get(0), rank, r.get(1)), r.get(2)));
        }
    }
    found.sort_by(|a, b| b.0.cmp(&a.0));
    let more = found.len() as i64 > limit;
    found.truncate(limit as usize);
    let next = found.last().filter(|_| more).map(|((ts, rank, id), _)| {
        format!(
            "{}|{rank}|{id}",
            ts.to_rfc3339_opts(chrono::SecondsFormat::Micros, true)
        )
    });
    Ok(json!({"data": found.into_iter().map(|(_, v)| v).collect::<Vec<_>>(), "next": next}))
}

/// How many entries fit the same search over time, by level. The step is chosen so that a chart has about sixty of them.
pub async fn volume(studio: &Studio, query: &Asked) -> Result<Value> {
    let (since, until) = window(query)?;
    let span = (until - since).num_seconds();
    let step = [
        10, 30, 60, 300, 900, 1800, 3600, 7200, 10_800, 21_600, 43_200, 86_400,
    ]
    .into_iter()
    .find(|step| span / step <= 62)
    .unwrap_or(86_400);
    let mut points: BTreeMap<i64, [i64; 3]> = (since.timestamp() / step * step..until.timestamp())
        .step_by(step as usize)
        .map(|t| (t, [0; 3]))
        .collect();
    for (requests, wheres, with) in about(asked(query, "q").unwrap_or(""), since, until, None)? {
        let counts: Vec<String> = ["info", "warning", "error"]
            .iter()
            .filter_map(|n| LEVELS.iter().find(|(l, _, _)| l == n))
            .map(|(_, r, l)| format!("count(*) FILTER (WHERE {})", if requests { r } else { l }))
            .collect();
        for r in studio
            .db()
            .await?
            .query(
                &format!(
                    "SELECT {}, {} FROM {} x WHERE {wheres} GROUP BY 1",
                    slot("ts", step),
                    counts.join(", "),
                    if requests { REQUESTS } else { "control.lines" }
                ),
                &refs(&with),
            )
            .await?
        {
            if let Some(p) = points.get_mut(&r.get::<_, i64>(0)) {
                for (i, n) in p.iter_mut().enumerate() {
                    *n += r.get::<_, i64>(i + 1);
                }
            }
        }
    }
    Ok(json!({
        "step_seconds": step,
        "total": points.values().flatten().sum::<i64>(),
        "series": points.iter().map(|(t, [info, warning, error])| json!({"t": said(*t), "info": info, "warning": warning, "error": error})).collect::<Vec<_>>()
    }))
}
