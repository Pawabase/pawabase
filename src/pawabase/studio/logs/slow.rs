//! Statements of the database that took long.

use ax1s_db::{Record, Sql};
use std::collections::BTreeMap;

use crate::engine::Result;
use chrono::{TimeDelta, Utc};
use serde_json::{Value, json};

use crate::studio::client::Studio;
use crate::studio::logs::times::{said, slot, step_for};

/// The slowest statements over `over` milliseconds, and how many there were beside all of them.
///
/// Only slow statements are written down one by one. How many there were in all, and how long those took, is counted apart by every process.
pub async fn slow(
    studio: &Studio,
    minutes: i64,
    over: f64,
    limit: i64,
    service: Option<&str>,
) -> Result<Value> {
    let since = Utc::now() - TimeDelta::minutes(minutes);
    let at = slot("ts", step_for(minutes));
    let took = "(fields->>'duration_ms')::float8";
    let data = studio
        .rows(
            &format!(
                "SELECT jsonb_build_object('sql', message, 'service', \
             source, 'calls', count(*), 'avg_ms', avg({took}), 'max_ms', max({took}), \
             'p95_ms', percentile_cont(0.95) WITHIN GROUP (ORDER BY {took}), 'total_ms', \
             sum({took}), 'rows', avg((fields->>'rows')::float8), 'failed', count(*) FILTER \
             (WHERE level = 'error'), 'last', max(ts), 'slowest_request', \
             (array_agg(request_id ORDER BY {took} DESC))[1])
        FROM control.lines WHERE action = 'db.query' AND ts >= $1 AND ($3::text IS NULL \
             OR source = $3) GROUP BY message, source HAVING max({took}) >= $2 ORDER BY \
             max({took}) DESC LIMIT $4"
            ),
            &[&since, &over, &service, &limit],
        )
        .await?;
    let db = studio.db();
    let mut spans: BTreeMap<i64, (f64, f64, i64)> = BTreeMap::new();
    for row in db
        .all::<Record>(Sql::numbered(
            format!(
                "SELECT {at}, coalesce(sum(value) FILTER (WHERE name = \
             'db_queries'), 0), coalesce(sum(value) FILTER (WHERE name = 'db_query_ms'), 0) \
             FROM control.metrics WHERE ts >= $1 AND name IN ('db_queries', 'db_query_ms') AND \
             ($2::text IS NULL OR source = $2) GROUP BY 1"
            ),
            &[&since, &service],
        ))
        .await?
    {
        let span = spans.entry(row.get(0)).or_default();
        span.0 = row.get(1);
        span.1 = row.get(2);
    }
    for row in db
        .all::<Record>(Sql::numbered(
            format!(
                "SELECT {at}, count(*) FROM control.lines WHERE action = \
             'db.query' AND ts >= $1 AND {took} >= $2 AND ($3::text IS NULL OR source = $3) \
             GROUP BY 1"
            ),
            &[&since, &over, &service],
        ))
        .await?
    {
        spans.entry(row.get(0)).or_default().2 = row.get(1);
    }
    let (calls, ms) = spans.values().fold((0.0, 0.0), |sum, span| (sum.0 + span.0, sum.1 + span.1));
    Ok(json!({
        "window_minutes": minutes,
        "over_ms": over,
        "total_queries": calls as i64,
        "avg_ms": if calls > 0.0 { ms / calls } else { 0.0 },
        "data": data,
        "series": spans
            .iter()
            .map(|(t, (n, ms, slow))| {
                json!({
                    "t": said(*t),
                    "calls": *n as i64,
                    "slow": slow,
                    "avg_ms": if *n > 0.0 { ms / n } else { 0.0 }
                })
            })
            .collect::<Vec<_>>()
    }))
}
