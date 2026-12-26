//! What somebody should look at: things that go wrong now, in words, with the page to go to.

use kernel::Result;
use serde_json::{Value, json};

use crate::client::Studio;

/// Looks at the last `minutes` for requests, functions, background work, webhooks and mail that fail, and for secrets that are due.
///
/// Each needs a few of its kind before it is spoken of, so that one failure at night is not an alarm. The critical ones come first.
pub async fn advice(studio: &Studio, minutes: i64) -> Result<Value> {
    let window = if minutes == 60 {
        "the last hour".to_owned()
    } else {
        format!("the last {minutes} minutes")
    };
    let m = minutes as i32;
    let mut found = Vec::new();
    let mut say = |severity: &str, area: &str, title: &str, message: String, page: &str| {
        found.push(json!({
            "severity": severity,
            "area": area,
            "title": title,
            "message": message,
            "page": page
        }))
    };
    let client = studio.db().await?;
    let r = client
        .query_one(
            "SELECT coalesce(sum(n), 0)::bigint, coalesce(sum(n) FILTER \
             (WHERE cls = 5), 0)::bigint FROM control.sums WHERE bucket >= now() - \
             make_interval(mins => $1)",
            &[&m],
        )
        .await?;
    let (total, failed): (i64, i64) = (r.get(0), r.get(1));
    let part = |some: i64, all: i64| some as f64 / all.max(1) as f64;
    if total >= 20 && part(failed, total) >= 0.05 {
        say(
            if part(failed, total) >= 0.2 {
                "critical"
            } else {
                "warning"
            },
            "requests",
            "Requests are failing",
            format!(
                "{:.0}% of {total} requests in {window} ended in a server error.",
                100.0 * part(failed, total)
            ),
            "observability#errors",
        );
    }
    let limited: i64 = client
        .query_one(
            "SELECT coalesce(sum(n), 0)::bigint FROM control.dims WHERE \
             dim = 'status' AND name = '429' AND bucket >= now() - make_interval(mins => $1)",
            &[&m],
        )
        .await?
        .get(0);
    if limited >= 10 {
        say(
            "warning",
            "requests",
            "Requests are being rate limited",
            format!("{limited} requests in {window} were refused with 429 Too Many Requests."),
            "observability#requests",
        );
    }
    let r = client
        .query_one(
            "SELECT count(*), count(*) FILTER (WHERE failed) FROM \
             fn.calls WHERE at >= now() - make_interval(mins => $1)",
            &[&m],
        )
        .await?;
    let (total, failed): (i64, i64) = (r.get(0), r.get(1));
    if total >= 5 && part(failed, total) >= 0.1 {
        say(
            if part(failed, total) >= 0.3 {
                "critical"
            } else {
                "warning"
            },
            "functions",
            "Functions are failing",
            format!("{failed} of {total} calls to functions in {window} failed."),
            "functions",
        );
    }
    let r = client
        .query_one(
            "SELECT count(*), count(*) FILTER (WHERE state = 'failed') \
             FROM pb.jobs WHERE state IN ('done', 'failed') AND finished_at >= now() - \
             make_interval(mins => $1)",
            &[&m],
        )
        .await?;
    let (total, failed): (i64, i64) = (r.get(0), r.get(1));
    if total >= 5 && part(failed, total) >= 0.1 {
        say(
            if part(failed, total) >= 0.3 {
                "critical"
            } else {
                "warning"
            },
            "jobs",
            "Background work is failing",
            format!("{failed} of {total} pieces of background work in {window} failed."),
            "functions",
        );
    }
    for r in client
        .query(
            "SELECT target, count(*), count(*) FILTER (WHERE state = \
             'failed') FROM pb.jobs WHERE kind = 'webhook' AND state IN ('done', 'failed') AND \
             finished_at >= now() - make_interval(mins => $1) GROUP BY 1 HAVING count(*) >= 3 \
             AND 2 * count(*) FILTER (WHERE state = 'failed') >= count(*) LIMIT 20",
            &[&m],
        )
        .await?
    {
        say(
            "warning",
            "webhooks",
            "A webhook is not being delivered",
            format!(
                "{} failed {} of {} deliveries in {window}.",
                r.get::<_, String>(0),
                r.get::<_, i64>(2),
                r.get::<_, i64>(1)
            ),
            "webhooks",
        );
    }
    let mail: i64 = client
        .query_one(
            "SELECT count(*) FROM pb.jobs WHERE kind IN ('auth_mail', \
             'mail') AND state = 'failed' AND finished_at >= now() - make_interval(mins => \
             $1)",
            &[&m],
        )
        .await?
        .get(0);
    if mail > 0 {
        say(
            "warning",
            "mail",
            "Email is not arriving",
            format!("{mail} emails failed in {window}."),
            "mail",
        );
    }
    for r in client
        .query(
            "SELECT name FROM studio.secrets WHERE rotate_every_days IS \
             NOT NULL AND now() - rotated_at >= make_interval(days => rotate_every_days) ORDER \
             BY name LIMIT 20",
            &[],
        )
        .await?
    {
        say(
            "warning",
            "secrets",
            "A secret is due for a new value",
            format!(
                "{} has had the same value for longer than you chose.",
                r.get::<_, String>(0)
            ),
            "secrets",
        );
    }
    found.sort_by_key(|f| f["severity"] != "critical");
    Ok(json!({"window_minutes": minutes, "findings": found, "limits": [], "unavailable": []}))
}
