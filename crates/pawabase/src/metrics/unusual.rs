//! Looks for what is out of the ordinary, compared with the project's own last day.
//!
//! No limits are set by hand: 500 requests a minute is a quiet morning for one project and an
//! attack on another. The last five minutes are compared with every other five minutes of the day.

use std::collections::HashMap;

use deadpool_postgres::GenericClient;
use kernel::{App, Result};

/// This many five minutes are needed before "unusual" means anything: two hours.
const LEAST_PAST: i32 = 24;
/// So many usual steps above the usual is unusual.
const FAR: f64 = 6.0;

/// Something that was found.
struct Finding {
    kind: &'static str,
    /// Whom it is about, such as an address. Empty when it is the project as a whole.
    subject: String,
    severity: &'static str,
    title: String,
}

/// Five minutes of requests.
#[derive(Clone, Copy, Default)]
struct Window {
    requests: f64,
    /// The share that failed, from 0 to 1.
    failing: f64,
    average_ms: f64,
}

/// Looks once, and writes down what it finds. What was not seen for ten minutes is over.
pub async fn look(app: &App) -> Result<()> {
    let client = app.db().await?;
    let mut found = compare_with_the_day(&client).await?;
    found.extend(suspicious_addresses(&client).await?);
    for finding in &found {
        client
            .execute(
                "INSERT INTO control.detections (kind, subject, severity, title)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (kind, subject) WHERE closed_at IS NULL
                DO UPDATE SET last_seen = now(), title = excluded.title",
                &[
                    &finding.kind,
                    &finding.subject,
                    &finding.severity,
                    &finding.title,
                ],
            )
            .await?;
    }
    client
        .execute(
            "UPDATE control.detections SET closed_at = now()
            WHERE closed_at IS NULL AND last_seen < now() - interval '10 minutes'",
            &[],
        )
        .await?;
    Ok(())
}

/// The last day in five minutes each; 0 is the newest. Five minutes without requests are missing.
async fn windows(client: &impl GenericClient) -> Result<HashMap<i32, Window>> {
    let rows = client
        .query(
            "SELECT floor((extract(epoch FROM date_trunc('minute', now())) - 1
                    - extract(epoch FROM bucket)) / 300)::int,
                sum(n)::float8,
                coalesce(sum(n) FILTER (WHERE cls = 5), 0)::float8,
                (sum(dur_us) / greatest(sum(n), 1) / 1000)::float8
            FROM control.sums
            WHERE bucket >= now() - interval '1 day' AND bucket < date_trunc('minute', now())
            GROUP BY 1",
            &[],
        )
        .await?;
    Ok(rows
        .iter()
        .map(|row| {
            let (requests, failed): (f64, f64) = (row.get(1), row.get(2));
            let window = Window {
                requests,
                failing: failed / requests.max(1.0),
                average_ms: row.get(3),
            };
            (row.get(0), window)
        })
        .collect())
}

/// Traffic, failures and speed of the last five minutes beside the rest of the day.
async fn compare_with_the_day(client: &impl GenericClient) -> Result<Vec<Finding>> {
    let windows = windows(client).await?;
    let oldest = windows.keys().copied().max().unwrap_or(0);
    if oldest < LEAST_PAST {
        return Ok(Vec::new());
    }
    let window = |index: i32| windows.get(&index).copied().unwrap_or_default();
    let now = window(0);
    let past: Vec<Window> = (1..=oldest).map(window).collect();
    let project = |kind, severity, title| Finding {
        kind,
        subject: String::new(),
        severity,
        title,
    };
    let mut found = Vec::new();

    let requests = past.iter().map(|window| window.requests).collect();
    let (distance, usual) = distance_from_usual(now.requests, requests, 20.0);
    if distance > FAR && now.requests > 3.0 * usual {
        let times = now.requests / usual.max(1.0);
        found.push(project(
            "traffic_spike",
            "warning",
            format!("Traffic is {times:.0}x normal"),
        ));
    }

    // One failure among three requests is no pattern, so quiet times say nothing about these.
    let busy: Vec<&Window> = past
        .iter()
        .filter(|window| window.requests >= 10.0)
        .collect();
    if now.requests < 20.0 || busy.len() < LEAST_PAST as usize {
        return Ok(found);
    }
    let failing = busy.iter().map(|window| window.failing).collect();
    let (distance, _) = distance_from_usual(now.failing, failing, 0.005);
    if distance > FAR && now.failing >= 0.02 {
        let percent = now.failing * 100.0;
        found.push(project(
            "error_spike",
            "critical",
            format!("{percent:.0}% of requests are failing"),
        ));
    }
    let speed = busy.iter().map(|window| window.average_ms).collect();
    let (distance, usual) = distance_from_usual(now.average_ms, speed, 50.0);
    if distance > FAR && now.average_ms > 2.0 * usual {
        let slow = now.average_ms;
        found.push(project(
            "slow",
            "warning",
            format!(
                "Requests are much slower than usual: {slow:.0} ms on average, normally {usual:.0} ms"
            ),
        ));
    }
    Ok(found)
}

/// Addresses that behave like an attack: many refusals, or many addresses that do not exist.
async fn suspicious_addresses(client: &impl GenericClient) -> Result<Vec<Finding>> {
    let rows = client
        .query(
            "SELECT ip, count(*) FILTER (WHERE status IN (401, 403)),
                count(DISTINCT path) FILTER (WHERE status = 404)
            FROM control.requests
            WHERE at >= now() - interval '5 minutes' AND status IN (401, 403, 404) AND ip <> ''
            GROUP BY 1 HAVING count(*) >= 50",
            &[],
        )
        .await?;
    let mut found = Vec::new();
    for row in rows {
        let (ip, refused, paths): (String, i64, i64) = (row.get(0), row.get(1), row.get(2));
        if refused >= 50 {
            found.push(Finding {
                kind: "credential_guessing",
                subject: ip.clone(),
                severity: "critical",
                title: format!("{ip} was refused {refused} times in five minutes"),
            });
        }
        if paths >= 30 {
            found.push(Finding {
                kind: "scanning",
                subject: ip.clone(),
                severity: "warning",
                title: format!("{ip} tried {paths} addresses that do not exist"),
            });
        }
    }
    Ok(found)
}

/// How many usual steps `value` is above the usual, and what the usual is.
///
/// The middle value is used, not the average: one wild hour yesterday would lift an average, and
/// today's wild hour would then look normal. A step is how far values usually lie from the middle
/// (the median absolute deviation; 1.4826 makes it comparable to a standard deviation), and never
/// less than `least` or a tenth of the usual, so a very steady project is not alarmed by little.
fn distance_from_usual(value: f64, mut past: Vec<f64>, least: f64) -> (f64, f64) {
    let usual = middle(&mut past);
    let mut distances: Vec<f64> = past.iter().map(|other| (other - usual).abs()).collect();
    let step = 1.4826 * middle(&mut distances);
    let distance = (value - usual) / step.max(least).max(usual * 0.1);
    (distance, usual)
}

fn middle(values: &mut [f64]) -> f64 {
    values.sort_by(f64::total_cmp);
    values.get(values.len() / 2).copied().unwrap_or(0.0)
}
