//! The same counts by something else than time: by route, address, key, country, status or program.

use std::collections::{BTreeMap, HashMap};

use chrono::{TimeDelta, Utc};
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::logs::sums::{SUMS, Sum};
use crate::logs::times::{said, slot};

/// What counts can be broken down by. The word is a value of a column, and refused when there are no counts for it.
fn dimension(by: &str) -> Result<&str> {
    if ["route", "ip", "key", "country", "status", "agent"].contains(&by) {
        Ok(by)
    } else {
        Err(Error::invalid(
            "by is route, ip, key, country, status or agent.",
        ))
    }
}
/// The largest of them, in the order the page asked for, each with its share of all requests.
pub async fn breakdown(
    studio: &Studio,
    minutes: i64,
    by: &str,
    order: &str,
    limit: i64,
    service: Option<&str>,
) -> Result<Value> {
    dimension(by)?;
    let order = match order {
        "requests" => "3",
        "errors" => "2",
        "client_errors" => "8",
        "bandwidth" => "6",
        "slowest" => "9",
        "time" => "4",
        _ => {
            return Err(Error::invalid(
                "order is requests, errors, client_errors, bandwidth, slowest or time.",
            ));
        }
    };
    let since = Utc::now() - TimeDelta::minutes(minutes + 5);
    // a route's name starts with the part that answers it
    let of = service.map(|n| format!("{n} ")).unwrap_or_default();
    let client = studio.db().await?;
    let rows = client
        .query(
            &format!(
                "SELECT name, sum(e5)::bigint, {SUMS}, sum(e4)::bigint, \
             (sum(dur_us) / greatest(sum(n), 1))::bigint FROM control.dims WHERE dim = $1 AND \
             bucket >= $2 AND starts_with(name, $3) GROUP BY 1 ORDER BY {order} DESC, 1 LIMIT \
             $4"
            ),
            &[&by, &since, &of, &limit],
        )
        .await?;
    let total: i64 = client
        .query_one(
            "SELECT coalesce(sum(n), 0)::bigint FROM control.dims WHERE \
             dim = $1 AND bucket >= $2 AND starts_with(name, $3)",
            &[&by, &since, &of],
        )
        .await?
        .get(0);
    // a key is known by its name
    let names: HashMap<String, String> = if by == "key" {
        client
            .query("SELECT id, name FROM pb.api_keys", &[])
            .await?
            .iter()
            .map(|r| (r.get(0), r.get(1)))
            .collect()
    } else {
        HashMap::new()
    };
    Ok(json!({
        "data": rows
            .iter()
            .map(|r| {
                let sum = Sum {
                    e5: r.get(1),
                    e4: r.get(7),
                    ..Sum::read(r, 2)
                };
                let mut v = sum.view();
                v.remove("requests");
                let (errors, name) = (v.remove("server_errors"), r.get::<_, String>(0));
                v.extend([
                    ("name".into(), json!(name)),
                    ("label".into(), json!(names.get(&name))),
                    ("n".into(), json!(sum.n)),
                    ("errors".into(), json!(errors)),
                    (
                        "share".into(),
                        json!(if total > 0 {
                            sum.n as f64 / total as f64
                        } else {
                            0.0
                        }),
                    ),
                ]);
                v
            })
            .collect::<Vec<_>>()
    }))
}

/// Every route of one service, with a small chart for each. Each chart is a list as long as `times`.
pub async fn routes(studio: &Studio, minutes: i64, service: &str, limit: i64) -> Result<Value> {
    let step = match minutes {
        ..=180 => 300,
        ..=1440 => 1800,
        ..=10_080 => 21_600,
        _ => 43_200,
    };
    let now = Utc::now().timestamp();
    let first = (now - minutes * 60) / step * step;
    let stamps: Vec<i64> = (first..=now).step_by(step as usize).collect();
    let rows = studio
        .db()
        .await?
        .query(
            &format!(
                "SELECT name, {}, sum(n)::bigint, sum(e4)::bigint, \
             sum(e5)::bigint, sum(bytes_in)::bigint, sum(bytes_out)::bigint FROM control.dims \
             WHERE dim = 'route' AND bucket >= to_timestamp($1::float8) AND starts_with(name, \
             $2) GROUP BY 1, 2",
                slot("bucket", step)
            ),
            &[&(first as f64), &format!("{service} ")],
        )
        .await?;
    let mut all: BTreeMap<String, [Vec<i64>; 5]> = BTreeMap::new();
    for r in &rows {
        let at = ((r.get::<_, i64>(1) - first) / step) as usize;
        if at >= stamps.len() {
            continue;
        }
        let one = all
            .entry(r.get(0))
            .or_insert_with(|| std::array::from_fn(|_| vec![0; stamps.len()]));
        for (i, column) in one.iter_mut().enumerate() {
            column[at] = r.get(i + 2);
        }
    }
    let mut routes: Vec<_> = all.into_iter().collect();
    routes.sort_by_key(|(_, c)| -c[0].iter().sum::<i64>());
    routes.truncate(limit as usize);
    Ok(json!({
        "window_minutes": minutes,
        "step_seconds": step,
        "times": stamps.iter().map(|t| said(*t)).collect::<Vec<_>>(),
        "routes": routes
            .iter()
            .map(|(name, [n, refused, failed, bytes_in, bytes_out])| {
                json!({
                    "name": name,
                    "n": n,
                    "refused": refused,
                    "failed": failed,
                    "bytes_in": bytes_in,
                    "bytes_out": bytes_out
                })
            })
            .collect::<Vec<_>>()
    }))
}

/// One route, address or key by itself, over time.
pub async fn one(studio: &Studio, minutes: i64, by: &str, name: &str) -> Result<Value> {
    dimension(by)?;
    let step = match minutes {
        ..=1440 => 300,
        ..=10_080 => 3600,
        _ => 21_600,
    };
    let rows = studio
        .db()
        .await?
        .query(
            &format!(
                "SELECT {}, {SUMS}, sum(e4)::bigint, sum(e5)::bigint FROM \
             control.dims WHERE dim = $1 AND name = $2 AND bucket >= $3 GROUP BY 1 ORDER BY 1",
                slot("bucket", step)
            ),
            &[&by, &name, &(Utc::now() - TimeDelta::minutes(minutes + 5))],
        )
        .await?;
    let sums: Vec<(i64, Sum)> = rows
        .iter()
        .map(|r| {
            (
                r.get(0),
                Sum {
                    e4: r.get(6),
                    e5: r.get(7),
                    ..Sum::read(r, 1)
                },
            )
        })
        .collect();
    let mut all = Sum::default();
    for (_, sum) in &sums {
        all.add(sum);
    }
    Ok(json!({
        "name": name,
        "totals": all.view(),
        "series": sums.iter().map(|(t, sum)| sum.at(*t)).collect::<Vec<_>>()
    }))
}
