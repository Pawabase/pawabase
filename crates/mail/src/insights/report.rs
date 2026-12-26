//! What became of a project's mail over a time, compared with the time before it.

use std::collections::{BTreeMap, HashMap};

use chrono::{DateTime, TimeDelta, Utc};
use kernel::{App, Result};
use serde_json::{Value, json};

use super::reasons::reason;

/// The numbers every group is counted by. `out` is what left, whatever happened to it later.
const COUNTS: &str = "'total', count(*), 'out', count(*) FILTER (WHERE status IN ('sent', \
    'delivered', 'bounced', 'complained')), 'delivered', \
    count(*) FILTER (WHERE status IN ('delivered', 'complained')), 'bounced', \
    count(*) FILTER (WHERE status = 'bounced'), 'complained', \
    count(*) FILTER (WHERE status = 'complained'), 'failed', \
    count(*) FILTER (WHERE status = 'failed'), 'held', \
    count(*) FILTER (WHERE status = 'suppressed'), 'waiting', \
    count(*) FILTER (WHERE status IN ('queued', 'scheduled', 'sending')), \
    'opened', count(*) FILTER (WHERE provider_response::text ~ \
    'message\\.(opened|clicked)'), 'clicked', count(*) FILTER (WHERE \
    provider_response::text LIKE '%message.clicked%')";

/// Everything the Insights page shows, for the last so many minutes.
///
/// The step of the series grows with the time, so the picture always has some 15 to 90 points.
/// Steps without mail are filled with zeros, or a chart would draw a line across the gap.
pub async fn report(app: &App, minutes: i64) -> Result<Value> {
    let step = match minutes {
        ..=15 => 60,
        ..=60 => 120,
        ..=360 => 600,
        ..=1440 => 1800,
        ..=10_080 => 21_600,
        ..=20_160 => 43_200,
        _ => 86_400i64,
    };
    let now = Utc::now();
    let (since, before) = (
        now - TimeDelta::minutes(minutes),
        now - TimeDelta::minutes(2 * minutes),
    );
    let client = app.db().await?;
    let totals = async |from: DateTime<Utc>, to: DateTime<Utc>| -> Result<Value> {
        Ok(client
            .query_one(
                &format!(
                    "SELECT jsonb_build_object({COUNTS}) \
                        FROM mail.messages WHERE created_at >= $1 \
                        AND created_at < $2"
                ),
                &[&from, &to],
            )
            .await?
            .get(0))
    };
    let grouped = async |column: &str| -> Result<Vec<Value>> {
        Ok(client
            .query(
                &format!(
                    "SELECT jsonb_build_object('name', {column}, {COUNTS}) \
                        FROM mail.messages WHERE created_at >= $1 \
                        GROUP BY {column} ORDER BY count(*) DESC, 1 \
                        LIMIT 50"
                ),
                &[&since],
            )
            .await?
            .iter()
            .map(|row| row.get(0))
            .collect())
    };
    let mut points: BTreeMap<i64, [i64; 3]> = (since.timestamp() / step * step..=now.timestamp())
        .step_by(step as usize)
        .map(|t| (t, [0; 3]))
        .collect();
    for row in client
        .query(
            &format!(
                "SELECT (floor(extract(epoch FROM created_at) / {step}) * {step})::bigint, \
                    count(*) FILTER (WHERE status IN ('sent', 'delivered')), \
                    count(*) FILTER (WHERE status IN ('failed', 'bounced', 'complained')), \
                    count(*) FILTER (WHERE status = 'suppressed') \
                    FROM mail.messages WHERE created_at >= $1 \
                    GROUP BY 1"
            ),
            &[&since],
        )
        .await?
    {
        if let Some(p) = points.get_mut(&row.get::<_, i64>(0)) {
            *p = [row.get(1), row.get(2), row.get(3)];
        }
    }
    let said = |t: i64| {
        DateTime::from_timestamp(t, 0)
            .unwrap_or_default()
            .to_rfc3339()
    };
    let list = |rows: Vec<tokio_postgres::Row>| {
        rows.iter()
            .map(|row| row.get::<_, Value>(0))
            .collect::<Vec<_>>()
    };
    let hours = list(
        client
            .query(
                "SELECT jsonb_build_object('t', date_trunc('hour', created_at), 'n', \
                    count(*)) FROM mail.messages WHERE created_at >= $1 \
                    AND status IN ('sent', 'delivered', 'bounced', 'complained') \
                    GROUP BY date_trunc('hour', created_at) \
                    ORDER BY date_trunc('hour', created_at)",
                &[&since],
            )
            .await?,
    );
    // someone's message to several people counts once for each domain
    let domains = list(
        client
            .query(
                "SELECT jsonb_build_object('name', d, 'total', count(*), 'problems', \
                    count(*) FILTER (WHERE status IN ('failed', 'bounced', 'complained'))) \
                    FROM (SELECT DISTINCT m.id, m.status, lower(rtrim(split_part(a, '@', 2), \
                    ' >')) d FROM mail.messages m, unnest(m.\"to\") a WHERE m.created_at >= $1) x \
                    WHERE d <> '' GROUP BY d ORDER BY count(*) DESC, d \
                    LIMIT 10",
                &[&since],
            )
            .await?,
    );
    let speed: Value = client
        .query_one(
            "SELECT jsonb_build_object('total', count(*), 'under_2', \
                count(*) FILTER (WHERE w < 2), 'under_10', count(*) FILTER (WHERE w < 10), \
                'under_60', count(*) FILTER (WHERE w < 60), 'under_300', \
                count(*) FILTER (WHERE w < 300)) \
                FROM (SELECT extract(epoch FROM sent_at - created_at) w FROM mail.messages \
                WHERE created_at >= $1 AND sent_at IS NOT NULL AND scheduled_at IS NULL) x",
            &[&since],
        )
        .await?
        .get(0);
    let (mut reasons, mut addresses): (HashMap<&str, Value>, HashMap<String, Value>) =
        Default::default();
    for row in client
        .query(
            "SELECT id, status, coalesce(error, ''), \"to\", \
                coalesce(provider_response->'recipients', '{}'), created_at \
                FROM mail.messages WHERE created_at >= $1 \
                AND status IN ('failed', 'bounced', 'complained') \
                ORDER BY id DESC LIMIT 1000",
            &[&since],
        )
        .await?
    {
        let (id, status, error, to, each, at): (
            String,
            String,
            String,
            Vec<String>,
            Value,
            DateTime<Utc>,
        ) = (
            row.get(0),
            row.get(1),
            row.get(2),
            row.get(3),
            row.get(4),
            row.get(5),
        );
        let why = reason(&status, &error);
        // the newest of each kind is the one worth opening
        let e = reasons.entry(why).or_insert_with(|| {
            json!({
                "reason": why,
                "n": 0,
                "id": id,
                "error": error.chars().take(300).collect::<String>(),
            })
        });
        e["n"] = (e["n"].as_i64().unwrap_or(0) + 1).into();
        // to several people, only the provider's own report says whose copy went wrong
        let named: Vec<&String> = to
            .iter()
            .filter(|a| {
                each[a.as_str()]
                    .as_str()
                    .is_some_and(|s| ["failed", "bounced", "complained"].contains(&s))
            })
            .collect();
        for a in if named.is_empty() && to.len() == 1 {
            to.iter().collect()
        } else {
            named
        } {
            let e = addresses.entry(a.clone()).or_insert_with(|| {
                json!({
                    "address": a,
                    "n": 0,
                    "status": status,
                    "reason": why,
                    "id": id,
                    "last": at,
                })
            });
            e["n"] = (e["n"].as_i64().unwrap_or(0) + 1).into();
        }
    }
    let ranked = |all: Vec<Value>| {
        let mut all = all;
        all.sort_by_key(|v| -v["n"].as_i64().unwrap_or(0));
        all.truncate(50);
        all
    };
    let series: Vec<Value> = points
        .iter()
        .map(|(t, [arrived, problems, held])| {
            json!({"t": said(*t), "arrived": arrived, "problems": problems, "held": held})
        })
        .collect();
    Ok(json!({
        "window_minutes": minutes,
        "step_seconds": step,
        "totals": totals(since, now + TimeDelta::minutes(1)).await?,
        "previous": totals(before, since).await?,
        "series": series,
        "templates": grouped("coalesce(template, '')").await?,
        "sources": grouped("source").await?,
        "domains": domains,
        "reasons": ranked(reasons.into_values().collect()),
        "addresses": ranked(addresses.into_values().collect()),
        "speed": speed,
        "hours": hours,
        "allowance": [],
    }))
}
