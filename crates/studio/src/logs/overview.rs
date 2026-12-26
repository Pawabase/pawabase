//! The first page: what the project was asked in a span of time, beside the span before it.

use std::collections::{BTreeMap, HashMap};

use chrono::{TimeDelta, Utc};
use kernel::Result;
use serde_json::{Map, Value, json};

use crate::client::Studio;
use crate::logs::sums::{SUMS, Sum};
use crate::logs::times::slot;
use crate::request::{Asked, number};

/// Totals, a chart, and the same for each service; `each` gives every service a chart of its own.
///
/// The span and the one before it are read apart: the first in steps for the chart, the second only added up, to say how far things moved.
pub async fn overview(
    studio: &Studio,
    minutes: i64,
    service: Option<&str>,
    each: bool,
) -> Result<Value> {
    let step = match minutes {
        ..=180 => 60,
        ..=1440 => 300,
        ..=10_080 => 3600,
        _ => 21_600,
    };
    let now = Utc::now();
    let (since, before) = (
        now - TimeDelta::minutes(minutes),
        now - TimeDelta::minutes(2 * minutes),
    );
    let client = studio.db().await?;
    let rows = client
        .query(
            &format!(
                "SELECT {}, service, cls, {SUMS} FROM control.sums WHERE \
             bucket >= $1 AND ($2::text IS NULL OR service = $2) GROUP BY 1, 2, 3",
                slot("bucket", step)
            ),
            &[&since, &service],
        )
        .await?;
    let past = client
        .query(
            &format!(
                "SELECT cls, {SUMS} FROM control.sums WHERE bucket >= $1 AND \
             bucket < $2 AND ($3::text IS NULL OR service = $3) GROUP BY 1"
            ),
            &[&before, &since, &service],
        )
        .await?;
    drop(client);
    let noticed = studio
        .rows(
            "SELECT jsonb_build_object('id', id, 'kind', kind, 'title', \
             title, 'severity', severity, 'opened_at', opened_at, 'closed_at', closed_at) FROM \
             control.detections WHERE closed_at IS NULL OR closed_at >= $1 ORDER BY opened_at \
             DESC LIMIT 20",
            &[&since],
        )
        .await?;
    let (mut totals, mut was, mut points, mut services, mut classes) = (
        Sum::default(),
        Sum::default(),
        HashMap::<i64, Sum>::new(),
        HashMap::<String, (Sum, HashMap<i64, Sum>)>::new(),
        BTreeMap::<String, i64>::new(),
    );
    for r in &rows {
        let (t, name, cls): (i64, String, i16) = (r.get(0), r.get(1), r.get(2));
        let sum = Sum::of(r, 3, cls);
        totals.add(&sum);
        points.entry(t).or_default().add(&sum);
        *classes.entry(format!("{cls}xx")).or_default() += sum.n;
        let of = services.entry(name).or_default();
        of.0.add(&sum);
        of.1.entry(t).or_default().add(&sum);
    }
    for r in &past {
        was.add(&Sum::of(r, 1, r.get(0)));
    }
    let stamps: Vec<i64> = (since.timestamp() / step * step..=now.timestamp())
        .step_by(step as usize)
        .collect();
    let empty = Sum::default();
    let line = |of: &HashMap<i64, Sum>| {
        stamps
            .iter()
            .map(|t| of.get(t).unwrap_or(&empty).at(*t))
            .collect::<Vec<_>>()
    };
    let mut services: Vec<_> = services.into_iter().collect();
    services.sort_by_key(|(_, (sum, _))| -sum.n);
    let (now_, was) = (totals.view(), was.view());
    // how far each moved, as a part of what it was; nothing when there was nothing before
    let change: Map<String, Value> = now_
        .iter()
        .map(|(k, v)| {
            let (n, b) = (v.as_f64().unwrap_or(0.0), was[k].as_f64().unwrap_or(0.0));
            (
                k.clone(),
                if b == 0.0 {
                    Value::Null
                } else {
                    json!((n - b) / b)
                },
            )
        })
        .collect();
    Ok(json!({
        "window_minutes": minutes,
        "step_seconds": step,
        "totals": now_,
        "previous": was,
        "change": change,
        "series": line(&points),
        "by_status": classes,
        "detections": noticed,
        "by_service": services
            .iter()
            .map(|(name, (sum, over))| {
                let mut v = sum.view();
                v.insert("service".into(), json!(name));
                if each {
                    v.insert("series".into(), json!(line(over)));
                }
                v
            })
            .collect::<Vec<_>>()
    }))
}

/// Requests and bytes by the day, for the page of usage.
pub async fn usage(studio: &Studio, query: &Asked) -> Result<Value> {
    let days = number(query, "days", 30, 1, 90) as i32;
    let sql = "SELECT jsonb_build_object('day', day::date, 'requests', n, \
             'errors', e, 'bytes_in', i, 'bytes_out', o) FROM (SELECT date_trunc('day', \
             bucket) AS day, sum(n) n, coalesce(sum(n) FILTER (WHERE cls = 5), 0) e, \
             sum(bytes_in) i, sum(bytes_out) o FROM control.sums WHERE bucket >= \
             date_trunc('day', now()) - make_interval(days => $1::int) GROUP BY 1) x ORDER BY \
             day";
    Ok(json!({"data": studio.rows(sql, &[&days]).await?}))
}
