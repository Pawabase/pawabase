//! What one person did, over a year.

use chrono::{DateTime, Utc};
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::request::{Asked, asked, number};

/// Everything one person did: signing in, changing their account, calling the project.
const DID: &str = "SELECT 'h' || id AS id, CASE WHEN kind IN ('sign_in', \
             'sign_out', 'mfa', 'mfa_asked', 'session_ended') THEN 'signin' ELSE 'account' END \
             AS type, at, success AS ok, initcap(replace(kind, '_', ' ')) AS title, \
             concat_ws(', ', nullif(method, ''), reason) AS detail, ip, NULL::text AS route \
             FROM auth.history WHERE user_id = $1
  UNION ALL SELECT 'r' || id, 'request', at, status < 400, method || ' ' || path, status \
             || ' in ' || ms || ' ms', ip, route FROM control.requests WHERE user_id = $1";
/// How much they did on each day of the last 53 weeks, and what stands out in it.
pub async fn activity(studio: &Studio, id: &str) -> Result<Value> {
    let of = format!(
        "WITH did AS ({DID}), year AS (SELECT * FROM did WHERE at > \
             now() - interval '371 days')"
    );
    let days = studio
        .row(
            &format!(
                "{of} SELECT coalesce(jsonb_object_agg(day, about), '{{}}') \
             FROM (SELECT (at AT TIME ZONE 'UTC')::date AS day, jsonb_build_object('total', \
             count(*), 'failed', count(*) FILTER (WHERE NOT ok), 'signin', count(*) FILTER \
             (WHERE type = 'signin'), 'account', count(*) FILTER (WHERE type = 'account'), \
             'request', count(*) FILTER (WHERE type = 'request')) AS about FROM year GROUP BY \
             1) x"
            ),
            &[&id],
        )
        .await?;
    let sums = studio
        .row(
            &format!(
                "{of} SELECT jsonb_build_object('total', count(*), \
             'by_type', jsonb_build_object('signin', count(*) FILTER (WHERE type = 'signin'), \
             'account', count(*) FILTER (WHERE type = 'account'), 'request', count(*) FILTER \
             (WHERE type = 'request')),
        'summary', jsonb_build_object('last_seen', max(at), 'active_days', \
             count(DISTINCT (at AT TIME ZONE 'UTC')::date), 'failed', count(*) FILTER (WHERE \
             NOT ok), 'error_rate', coalesce(round(100.0 * count(*) FILTER (WHERE NOT ok) / \
             nullif(count(*), 0), 1), 0),
          'busiest_hour', mode() WITHIN GROUP (ORDER BY extract(hour FROM at AT TIME \
             ZONE 'UTC')::int), 'addresses', count(DISTINCT ip),
          'top_routes', (SELECT coalesce(jsonb_agg(jsonb_build_object('route', route, \
             'count', n) ORDER BY n DESC), '[]') FROM (SELECT route, count(*) n FROM year \
             WHERE route IS NOT NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 5) t))) FROM year"
            ),
            &[&id],
        )
        .await?;
    let mut all = sums.unwrap_or_default();
    all["days"] = days.unwrap_or_default();
    all["weeks"] = json!(53);
    Ok(all)
}

/// The same one by one, newest first. `before` is the time of the last one a page has.
pub async fn timeline(studio: &Studio, id: &str, query: &Asked) -> Result<Value> {
    let limit = number(query, "limit", 30, 1, 100);
    let before = asked(query, "before")
        .map(|b| {
            b.parse::<DateTime<Utc>>()
                .map_err(|_| Error::invalid("before is a time."))
        })
        .transpose()?;
    let data = studio
        .rows(
            &format!(
                "SELECT jsonb_build_object('id', id, 'type', type, 'at', at, \
             'ok', ok, 'title', title, 'detail', detail, 'ip', ip) FROM ({DID}) x WHERE \
             ($2::text IS NULL OR type = $2) AND ($3::timestamptz IS NULL OR at < $3) ORDER BY \
             at DESC LIMIT $4"
            ),
            &[&id, &asked(query, "type"), &before, &limit],
        )
        .await?;
    let next = if data.len() as i64 == limit {
        data.last().map(|l| l["at"].clone())
    } else {
        None
    };
    Ok(json!({"data": data, "next_before": next}))
}
