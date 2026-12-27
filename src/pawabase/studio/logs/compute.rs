//! What the machine did: processor, memory and the numbers every part of the server writes down now and then.

use ax1s_db::{Record, Sql, sql};
use std::collections::{BTreeMap, HashMap};

use crate::engine::Result;
use chrono::{TimeDelta, Utc};
use serde_json::{Value, json};

use crate::control::request_log::naming::PARTS;
use crate::studio::client::Studio;
use crate::studio::logs::times::{said, slot, step_for};

/// After so many seconds without a number, a program is not reporting any more.
const SILENT: f64 = 150.0;
/// The name this program writes its numbers under.
const PROGRAM: &str = "pawabase";

/// Each process with its latest numbers, its highest, and a chart. One that wrote nothing for 150 seconds is not reporting any more.
pub async fn compute(studio: &Studio, minutes: i64) -> Result<Value> {
    let step = step_for(minutes);
    let rows = studio
        .db()
        .all::<Record>(Sql::numbered(
            format!(
                "SELECT source, name, {}, avg(value), max(value) FROM \
             control.metrics WHERE ts >= $1 AND name = ANY($2::text[]) GROUP BY 1, 2, 3 ORDER \
             BY 3",
                slot("ts", step)
            ),
            &[
                &(Utc::now() - TimeDelta::minutes(minutes)),
                &vec!["cpu_percent", "memory_mb", "memory_limit_mb", "threads", "open_files", "up"],
            ],
        ))
        .await?;
    let mut all: BTreeMap<String, BTreeMap<String, Vec<(i64, f64, f64)>>> = BTreeMap::new();
    for row in &rows {
        all.entry(row.get(0)).or_default().entry(row.get(1)).or_default().push((
            row.get(2),
            row.get(3),
            row.get(4),
        ));
    }
    let ages: HashMap<String, f64> = studio
        .db()
        .all::<Record>(sql!(
            "SELECT source, extract(epoch FROM now() - max(ts))::float8 \
             FROM control.metrics WHERE name = 'up' AND ts >= now() - interval '1 day' GROUP \
             BY 1"
        ))
        .await?
        .iter()
        .map(|row| (row.get(0), row.get(1)))
        .collect();
    // The parts are one program and run or stop together. Studio lists each by its name.
    let seen = |name: &str| ages.get(name).is_some_and(|age| *age < SILENT);
    let program = seen(PROGRAM);
    if program {
        for part in PARTS {
            all.entry(part.into()).or_default();
        }
    }
    let running = |name: &str| seen(name) || program && PARTS.contains(&name);
    Ok(json!({
        "window_minutes": minutes,
        "step_seconds": step,
        "services": all.iter().map(|(name, series)| json!({
            "service": name, "latest": series.iter().filter_map(|(k, v)| Some((k.clone(), v.last()?.1))).collect::<BTreeMap<_, _>>(), "peak": series.iter().map(|(k, v)| (k.clone(), v.iter().map(|p| p.2).fold(0.0, f64::max))).collect::<BTreeMap<_, _>>(),
            "series": series.iter().map(|(k, v)| (k.clone(), v.iter().map(|(t, avg, max)| json!({"t": said(*t), "avg": avg, "max": max})).collect::<Vec<_>>())).collect::<BTreeMap<_, _>>(), "seconds_since_seen": ages.get(name), "reporting": running(name),
        })).collect::<Vec<_>>()
    }))
}

/// The names of the numbers there are, and who writes each.
pub async fn metrics(studio: &Studio) -> Result<Value> {
    let sql = "SELECT jsonb_build_object('name', name, 'sources', \
             array_agg(DISTINCT source)) FROM control.metrics WHERE ts >= now() - interval '1 \
             day' GROUP BY name ORDER BY name";
    Ok(json!({"data": studio.rows(sql, &[]).await?}))
}

/// One number over time, a line for each who writes it.
pub async fn metric(
    studio: &Studio,
    minutes: i64,
    name: &str,
    source: Option<&str>,
) -> Result<Value> {
    let step = step_for(minutes);
    let rows = studio
        .db()
        .all::<Record>(Sql::numbered(
            format!(
                "SELECT source, {}, avg(value), max(value), sum(value) FROM \
             control.metrics WHERE name = $1 AND ts >= $2 AND ($3::text IS NULL OR source = \
             $3) GROUP BY 1, 2 ORDER BY 2",
                slot("ts", step)
            ),
            &[&name, &(Utc::now() - TimeDelta::minutes(minutes)), &source],
        ))
        .await?;
    let mut lines: BTreeMap<String, Vec<(i64, f64, f64, f64)>> = BTreeMap::new();
    for row in &rows {
        lines.entry(row.get(0)).or_default().push((row.get(1), row.get(2), row.get(3), row.get(4)));
    }
    Ok(json!({
        "name": name,
        "step_seconds": step,
        "lines": lines.iter().map(|(source, p)| json!({
        "source": source,
        "points": p
            .iter()
            .map(
                |(t, avg, max, sum)| json!({"t": said(*t), "avg": avg, "max": max, "sum": sum}),
            )
            .collect::<Vec<_>>(),
        "mean": p.iter().map(|p| p.1).sum::<f64>() / p.len().max(1) as f64
        })).collect::<Vec<_>>()
    }))
}
