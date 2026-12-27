//! What functions did: calls someone waited for and runs nobody did, together, and trying one by hand.

use crate::engine::Result;
use ax1s_db::{Record, Sql};
use serde_json::{Value, json};

use crate::studio::answer::Answer;
use crate::studio::client::Studio;
use crate::studio::functions::definitions::at;
use crate::studio::jobs;
use crate::studio::request::{Asked, asked, number};

/// Calls someone waited for, and the tries of those nobody did.
pub const RUNS: &str = "(SELECT c.id, c.function, c.at, c.method, c.path, c.status, \
             c.failed, c.ms, 'call' AS started_by, NULL::text AS job_id, c.logs, c.error FROM \
             fn.calls c
    UNION ALL SELECT 't' || t.id, j.target, t.at, 'POST', '/', t.status, t.error IS NOT \
             NULL, t.ms, j.started_by, j.id, t.logs, t.error FROM fn.tries t JOIN pb.jobs j ON \
             j.id = t.job AND j.kind = 'function')";

/// Runs a function once with what the page sent. It is a real run: what it changes stays changed.
pub async fn attempt(studio: &Studio, name: &str, body: Value) -> Result<Answer> {
    let mut sent = body.clone();
    // Studio's own credential is not the project's
    if let Some(headers) = sent.get_mut("headers").and_then(Value::as_object_mut) {
        headers.retain(|k, _| {
            !matches!(k.to_ascii_lowercase().as_str(), "apikey" | "authorization" | "host")
        });
    }
    let mut got = studio.ask("POST", &at(name, "/try"), Some(sent)).await?;
    let mut logs = pairs(&got["logs"]);
    if let Some(error) = got["error"]
        .as_str()
        .filter(|e| !logs.iter().any(|l| l[1].as_str().is_some_and(|m| m.contains(*e))))
    {
        logs.push(json!(["error", error]));
    }
    got["logs"] = logs.into();
    Ok(got.into())
}

/// The latest runs of a function, with what each logged.
pub async fn list(studio: &Studio, name: &str, query: &Asked) -> Result<Answer> {
    let failed = asked(query, "result").map(|r| r == "failed");
    let rows = studio
        .rows(
            &format!(
                "SELECT jsonb_build_object('id', r.id, 'at', r.at, 'method', \
             r.method, 'path', r.path, 'status', r.status, 'failed', r.failed, 'ms', r.ms, \
             'started_by', r.started_by, 'job_id', r.job_id, 'logs', r.logs, 'error', r.error) \
             FROM {RUNS} r
                WHERE r.function = $1 AND ($2::bool IS NULL OR r.failed = $2) ORDER BY \
             r.at DESC LIMIT $3"
            ),
            &[&name, &failed, &number(query, "limit", 100, 1, 500)],
        )
        .await?;
    Ok(json!({
        "data": rows
            .into_iter()
            .map(|mut r| {
                let mut logs = pairs(&r["logs"]);
                if let Some(error) = r["error"].as_str().filter(|e| {
                    !logs
                        .iter()
                        .any(|l| l[1].as_str().is_some_and(|m| m.contains(*e)))
                }) {
                    logs.push(json!(["error", error]));
                }
                r["logs"] = logs.into();
                r
            })
            .collect::<Vec<_>>()
    })
    .into())
}

/// A function's runs over the last hours, for a chart, and how long the middle and the slowest twentieth took.
pub async fn timeline(studio: &Studio, name: &str, query: &Asked) -> Result<Answer> {
    let (step, hours) = jobs::steps(query);
    let data = studio
        .rows(
            &format!(
                "SELECT jsonb_build_object('t', t, 'total', n, 'failed', \
             bad) FROM (SELECT (floor(extract(epoch FROM r.at) / $1::float8) * \
             $1::float8)::bigint t, count(*) n, count(*) FILTER (WHERE r.failed) bad FROM \
             {RUNS} r WHERE r.function = $2 AND r.at >= now() - make_interval(hours => $3) \
             GROUP BY 1) x ORDER BY t"
            ),
            &[&(step as f64), &name, &hours],
        )
        .await?;
    let row = studio
        .db()
        .one::<Record>(Sql::numbered(
            format!(
                "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY r.ms), \
             percentile_cont(0.95) WITHIN GROUP (ORDER BY r.ms) FROM {RUNS} r WHERE r.function \
             = $1 AND r.at >= now() - make_interval(hours => $2)"
            ),
            &[&name, &hours],
        ))
        .await?;
    Ok(json!({"step": step, "data": data, "middle": row.get::<_, Option<f64>>(0), "slow": row.get::<_, Option<f64>>(1)}).into())
}

/// What a function logged, as `[level, text]`.
pub fn pairs(logs: &Value) -> Vec<Value> {
    logs.as_array()
        .map(|all| {
            all.iter()
                .map(|l| {
                    json!([
                        l["level"].as_str().unwrap_or("log"),
                        l["message"].as_str().unwrap_or_default()
                    ])
                })
                .collect()
        })
        .unwrap_or_default()
}
