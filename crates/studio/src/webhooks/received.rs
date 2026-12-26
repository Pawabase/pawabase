//! The messages that came: what each was, whether it was taken, and what its function made of it.

use kernel::jobs::{Jobs, NewJob};
use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::Answer;
use crate::client::Studio;
use crate::jobs;
use crate::request::{Asked, asked, number};

/// One message, with the state of the run it started.
const GOT: &str = "jsonb_build_object('id', r.id, 'source', r.source, 'type', \
             nullif(r.type, ''), 'key', r.key, 'function', j.target, 'state', CASE j.state \
             WHEN 'cancelled' THEN 'stopped' ELSE j.state END, 'refused', r.refused, 'at', \
             r.at, 'attempts', coalesce(j.attempts, 0), 'error', j.error, 'status', \
             j.result->'status', 'ms', j.duration_ms)";

/// The latest messages. `result` is a state of the run, or `refused`, or `kept` for one that was taken and started nothing.
pub async fn list(studio: &Studio, query: &Asked) -> Result<Answer> {
    let result = asked(query, "result");
    let state = result
        .filter(|r| !matches!(*r, "kept" | "refused"))
        .map(|r| if r == "stopped" { "cancelled" } else { r });
    Ok(json!({
    "data": studio.rows(&format!("SELECT {GOT} FROM fn.received r LEFT JOIN pb.jobs j ON j.id \
             = r.job WHERE ($1::text IS NULL OR r.source = $1) AND ($2::text IS NULL OR \
             j.state = $2) AND ($3::text IS DISTINCT FROM 'refused' OR r.refused IS NOT NULL) \
             AND ($3::text IS DISTINCT FROM 'kept' OR (r.refused IS NULL AND j.id IS NULL)) \
             ORDER BY r.id DESC LIMIT $4"),
                &[&asked(query, "source").or(asked(query, "webhook")), &state, &result, &number(query, "limit", 100, 1, 1000)]).await?
}).into())
}

/// Messages over the last hours, in about fifty steps, for a chart.
pub async fn timeline(studio: &Studio, query: &Asked) -> Result<Answer> {
    let (step, hours) = jobs::steps(query);
    Ok(json!({
    "step": step,
    "data": studio.rows("SELECT jsonb_build_object('t', t, 'total', n, 'failed', \
             bad) FROM (SELECT (floor(extract(epoch FROM r.at) / $1) * $1)::bigint t, count(*) \
             n, count(*) FILTER (WHERE r.refused IS NOT NULL OR j.state = 'failed') bad FROM \
             fn.received r LEFT JOIN pb.jobs j ON j.id = r.job
                WHERE r.at >= now() - make_interval(hours => $2) AND ($3::text IS NULL \
             OR r.source = $3) GROUP BY 1) x ORDER BY t", &[&(step as f64), &hours, &asked(query, "source").or(asked(query, "webhook"))]).await?
}).into())
}

/// Runs again the messages that were chosen, or every one whose run failed lately.
pub async fn replay(studio: &Studio, body: Value) -> Result<Answer> {
    let ids: Option<Vec<String>> = body["ids"].as_array().map(|all| {
        all.iter()
            .filter_map(|v| v.as_str().map(str::to_owned))
            .take(1000)
            .collect()
    });
    let hours = body["hours"].as_i64().unwrap_or(24).clamp(1, 24 * 30) as i32;
    let source = body["source"]
        .as_str()
        .or(body["target"].as_str())
        .filter(|v| !v.is_empty());
    let found = studio
        .db()
        .await?
        .query(
            "SELECT r.id FROM fn.received r LEFT JOIN pb.jobs j ON j.id \
             = r.job WHERE r.refused IS NULL AND (j.id IS NULL OR j.state NOT IN ('waiting', \
             'running')) AND CASE WHEN $1::text[] IS NULL THEN j.state = 'failed' AND r.at >= \
             now() - make_interval(hours => $2) ELSE r.id = ANY($1) END AND ($3::text IS NULL \
             OR r.source = $3) ORDER BY r.id LIMIT 1000",
            &[&ids, &hours, &source],
        )
        .await?;
    for row in &found {
        again(studio, row.get(0), None).await?;
    }
    Ok(json!({"count": found.len()}).into())
}

/// One message with its headers, its body and the runs it started.
pub async fn one(studio: &Studio, id: &str) -> Result<Answer> {
    let row = studio
        .db()
        .await?
        .query_opt(
            &format!(
                "SELECT {GOT} || jsonb_build_object('headers', r.headers, \
             'repeats', r.repeats), r.body FROM fn.received r LEFT JOIN pb.jobs j ON j.id = \
             r.job WHERE r.id = $1"
            ),
            &[&id],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such message. Only the latest are kept."))?;
    let (mut found, raw): (Value, Vec<u8>) = (row.get(0), row.get(1));
    found["data"] = serde_json::from_slice(&raw)
        .unwrap_or_else(|_| String::from_utf8_lossy(&raw).into_owned().into());
    found["runs"] = jobs::of_received(studio, id).await?.into();
    Ok(found.into())
}

/// Runs one message again, as it came or with other data.
pub async fn run_again(studio: &Studio, id: &str, body: Value) -> Result<Answer> {
    let made = again(studio, id, body.get("data")).await?;
    studio
        .audit("received.replayed", id, json!({"as": made}))
        .await?;
    Ok(json!({"id": made}).into())
}

/// Queues the function a message's address has now, with that message. Refused messages are never run: nobody knows who sent them.
///
/// Gives back the new job's id. The message points at its latest run, and that run at the one before it.
async fn again(studio: &Studio, id: &str, data: Option<&Value>) -> Result<Option<String>> {
    let client = studio.db().await?;
    let row = client
        .query_opt(
            "SELECT r.source, s.function, r.refused, j.state IN \
             ('waiting', 'running'), r.key, r.type, r.at, r.job FROM fn.received r JOIN \
             fn.sources s ON s.name = r.source LEFT JOIN pb.jobs j ON j.id = r.job WHERE r.id \
             = $1",
            &[&id],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such message."))?;
    if row.get::<_, Option<String>>(2).is_some() {
        return Err(Error::conflict("It was refused, so it is not run."));
    }
    if row.get::<_, Option<bool>>(3) == Some(true) {
        return Err(Error::conflict("It is still waiting or running."));
    }
    let source: String = row.get(0);
    let function = row
        .get::<_, Option<String>>(1)
        .ok_or_else(|| Error::conflict("Choose a function for this webhook first."))?;
    // with other data it is given as an event of its own; without, the bytes as they came
    let payload = match data {
        Some(data) => json!({
            "received": id,
            "event": {"id": kernel::id(), "type": row.get::<_, String>(5), "time": row.get::<_, chrono::DateTime<chrono::Utc>>(6), "source": source, "data": data}
        }),
        None => json!({"received": id}),
    };
    let made = Jobs::enqueue(
        &client,
        &NewJob {
            started_by: format!("webhook:{source}"),
            ..NewJob::new("function", function, payload)
        },
    )
    .await?;
    client
        .execute(
            "UPDATE pb.jobs SET again_of = $2, by_hand = true WHERE id = $1",
            &[&made, &row.get::<_, Option<String>>(7)],
        )
        .await?;
    client
        .execute(
            "UPDATE fn.received SET job = $2 WHERE id = $1",
            &[&id, &made],
        )
        .await?;
    studio.app.jobs.wake();
    Ok(made)
}
