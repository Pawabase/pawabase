//! Runs nobody waited for: of functions, and of messages to other services. Both are the kernel's jobs, shown the same way.

use deadpool_postgres::GenericClient;
use kernel::{Error, Result, jobs::{Jobs, NewJob}};
use serde_json::{Value, json};
use crate::{Answer, Asked, S, asked, done, nothing, number};

/// How a job is told of. `e` is the endpoint of a message.
const JOB: &str = "jsonb_build_object('id', j.id, 'target', coalesce(e.name, j.target), 'state', CASE j.state WHEN 'cancelled' THEN 'stopped' ELSE j.state END, 'started_by', j.started_by, 'by_hand', j.by_hand,
    'event_type', coalesce(j.payload->'event'->>'type', CASE WHEN j.kind = 'webhook' THEN j.payload->>'type' END), 'event_id', j.event_id, 'received_id', j.payload->'received', 'again_of', j.again_of, 'attempts', j.attempts,
    'status', j.result->'status', 'ms', j.duration_ms, 'error', j.error, 'created_at', j.created_at, 'due', CASE WHEN j.state = 'waiting' THEN extract(epoch FROM j.due_at)::float8 END)";
const FROM: &str = "FROM pb.jobs j LEFT JOIN fn.endpoints e ON j.kind = 'webhook' AND e.id = j.target";
/// Every try, with what it logged or was answered.
const TRIES: &str = "(SELECT coalesce(jsonb_agg(jsonb_build_object('at', t.at, 'status', t.status, 'error', t.error, 'failed', t.error IS NOT NULL, 'answer', nullif(t.answer, ''), 'ms', t.ms,
    'logs', (SELECT coalesce(jsonb_agg(jsonb_build_array(l->>'level', l->>'message')), '[]') FROM jsonb_array_elements(CASE jsonb_typeof(t.logs) WHEN 'array' THEN t.logs ELSE '[]' END) l)) ORDER BY t.id), '[]') FROM fn.tries t WHERE t.job = j.id)";
const BODY: &str = "CASE WHEN j.kind = 'webhook' THEN jsonb_build_object('id', j.payload->>'id', 'type', j.payload->>'type', 'time', j.payload->'timestamp', 'data', j.payload->'data')
    WHEN j.payload ? 'event' THEN j.payload->'event' WHEN j.payload ? 'request' THEN j.payload->'request' WHEN j.payload ? 'received' THEN NULL ELSE j.payload->'data' END";

pub async fn answer(s: &S, kind: &'static str, method: &str, p: &[&str], q: &Asked, body: Value) -> Result<Answer> {
    match (method, p) {
        ("GET", []) => {
            let state = asked(q, "state").map(|v| if v == "stopped" { "cancelled" } else { v });
            let limit = number(q, "limit", 100, 1, 1000);
            let data = s.rows(&format!("SELECT {JOB} {FROM} WHERE j.kind = $1 AND ($2::text IS NULL OR j.state = $2) AND ($3::text IS NULL OR j.payload->>'schedule' = $3) AND ($4::text IS NULL OR e.name = $4 OR j.target = $4)
                AND ($5::text IS NULL OR j.started_by = 'webhook:' || $5) ORDER BY j.id DESC LIMIT $6"), &[&kind, &state, &asked(q, "trigger"), &asked(q, "webhook").or(asked(q, "target")), &asked(q, "source"), &limit]).await?;
            let waiting: i64 = s.db().await?.query_one("SELECT count(*) FROM pb.jobs WHERE kind = $1 AND state = 'waiting'", &[&kind]).await?.get(0);
            Ok(json!({"data": data, "waiting": waiting}).into())
        }
        ("GET", ["timeline"]) => {
            let (step, hours) = steps(q);
            let data = s.rows("SELECT jsonb_build_object('t', t, 'total', n, 'failed', bad) FROM (SELECT (floor(extract(epoch FROM j.created_at) / $1::float8) * $1::float8)::bigint t, count(*) n, count(*) FILTER (WHERE j.state = 'failed') bad FROM pb.jobs j LEFT JOIN fn.endpoints e ON e.id = j.target
                WHERE j.kind = $2 AND j.created_at >= now() - make_interval(hours => $3) AND ($4::text IS NULL OR j.target = $4 OR e.name = $4) GROUP BY 1) x ORDER BY t", &[&(step as f64), &kind, &hours, &asked(q, "webhook").or(asked(q, "target"))]).await?;
            Ok(json!({"step": step, "data": data}).into())
        }
        ("POST", ["replay"]) => {
            let word = |name: &str| body[name].as_str().filter(|v| !v.is_empty());
            let ids: Option<Vec<String>> = body["ids"].as_array().map(|all| all.iter().filter_map(|v| v.as_str().map(str::to_owned)).take(1000).collect());
            if ids.is_none() && body["failed"] != true { return Err(Error::invalid("Say which runs, or all that failed.")); }
            let hours = body["hours"].as_i64().unwrap_or(24).clamp(1, 24 * 30) as i32;
            let mut client = s.db().await?;
            let tx = client.transaction().await?;
            let found = tx.query("SELECT j.id FROM pb.jobs j LEFT JOIN fn.endpoints e ON e.id = j.target WHERE j.kind = $1 AND j.state NOT IN ('waiting', 'running') AND CASE WHEN $2::text[] IS NULL THEN j.state = 'failed' AND j.created_at >= now() - make_interval(hours => $3)
                AND NOT EXISTS (SELECT 1 FROM pb.jobs a WHERE a.again_of = j.id) ELSE j.id = ANY($2) END AND ($4::text IS NULL OR j.target = $4 OR e.name = $4) AND ($5::text IS NULL OR j.payload->>'schedule' = $5) AND ($6::text IS NULL OR j.started_by = 'webhook:' || $6) ORDER BY j.id LIMIT 1000",
                &[&kind, &ids, &hours, &word("target").or(word("webhook")), &word("trigger"), &word("source")]).await?;
            for row in &found { again(&tx, kind, row.get(0), None).await?; }
            tx.commit().await?;
            s.app.jobs.wake();
            s.audit(if kind == "webhook" { "deliveries.replayed" } else { "runs.replayed" }, "", json!({"count": found.len()})).await?;
            Ok(json!({"count": found.len()}).into())
        }
        ("GET", [id]) => Ok(one(s, kind, id).await?.into()),
        ("POST", [id, "again"]) => {
            let made = again(&s.db().await?, kind, id, body.get("data")).await?;
            s.app.jobs.wake();
            s.audit(if kind == "webhook" { "delivery.replayed" } else { "run.replayed" }, id, json!({"as": made})).await?;
            Ok(json!({"id": made}).into())
        }
        ("POST", [id, "now"]) => {
            if s.db().await?.execute("UPDATE pb.jobs SET due_at = now() WHERE id = $1 AND kind = $2 AND state = 'waiting'", &[id, &kind]).await? == 0 { return Err(Error::conflict("It is not waiting any more.")); }
            s.app.jobs.wake();
            done()
        }
        ("POST", [id, "stop"]) => {
            if s.db().await?.execute("UPDATE pb.jobs SET state = 'cancelled', finished_at = now(), locked_until = NULL WHERE id = $1 AND kind = $2 AND state IN ('waiting', 'running')", &[id, &kind]).await? == 0 { return Err(Error::conflict("It is not waiting any more.")); }
            s.app.tell(&format!("functions:stop:{id}")).await?;
            done()
        }
        _ => Err(nothing()),
    }
}
pub fn steps(q: &Asked) -> (i64, i32) { let hours = number(q, "hours", 24, 1, 24 * 30); (hours * 3600 / 48, hours as i32) }
async fn one(s: &S, kind: &str, id: &str) -> Result<Value> {
    let replays = "(SELECT coalesce(jsonb_agg(jsonb_build_object('id', a.id, 'state', CASE a.state WHEN 'cancelled' THEN 'stopped' ELSE a.state END, 'created_at', a.created_at) ORDER BY a.id DESC), '[]') FROM pb.jobs a WHERE a.again_of = j.id)";
    s.row(&format!("SELECT {JOB} || jsonb_build_object('tries', {TRIES}, 'replays', {replays}, 'body', {BODY}) {FROM} WHERE j.id = $1 AND j.kind = $2"), &[&id, &kind]).await?.ok_or_else(|| Error::not_found("There is no such run. Only the latest are kept."))
}
/// The runs a received message started, newest first.
pub async fn of_received(s: &S, id: &str) -> Result<Vec<Value>> { s.rows(&format!("SELECT {JOB} || jsonb_build_object('tries', {TRIES}, 'body', j.payload->'event'->'data') {FROM} WHERE j.kind = 'function' AND j.payload->>'received' = $1 ORDER BY j.id DESC LIMIT 50"), &[&id]).await }

/// Queues a run once more: as it was, or with other data. What happened stays as it was.
pub async fn again(client: &impl GenericClient, kind: &'static str, id: &str, data: Option<&Value>) -> Result<Option<String>> {
    let row = client.query_opt("SELECT target, payload, event_id, max_attempts, state IN ('waiting', 'running'), started_by FROM pb.jobs WHERE id = $1 AND kind = $2", &[&id, &kind]).await?.ok_or_else(|| Error::not_found("There is no such run. Only the latest are kept."))?;
    if row.get(4) { return Err(Error::conflict("It is still waiting or running.").code("not_finished")); }
    let mut payload: Value = row.get(1);
    if let Some(data) = data {
        // as it was it keeps its message id, so whoever got it can tell; with other data it is a new message
        if kind == "webhook" { payload["id"] = kernel::id().into(); payload["data"] = data.clone(); }
        else if payload["event"].is_object() { payload["event"]["id"] = kernel::id().into(); payload["event"]["data"] = data.clone(); }
        else if payload["request"].is_object() { payload["request"] = data.clone(); }
        else { payload["data"] = data.clone(); }
    }
    let job = NewJob { started_by: row.get(5), event_id: row.get(2), max_attempts: row.get(3), ..NewJob::new(kind, row.get::<_, String>(0), payload) };
    let made = Jobs::enqueue(client, &job).await?;
    client.execute("UPDATE pb.jobs SET again_of = $2, by_hand = true WHERE id = $1", &[&made, &id]).await?;
    Ok(made)
}
