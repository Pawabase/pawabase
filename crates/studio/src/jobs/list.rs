//! Reading the queue: a list of jobs, how many there were over time, and one of them with every try it had.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::answer::Answer;
use crate::client::Studio;
use crate::request::{Asked, asked, number};

/// How a job is told of. `e` is the endpoint of a message.
const JOB: &str = "jsonb_build_object('id', j.id, 'target', coalesce(e.name, \
             j.target), 'state', CASE j.state WHEN 'cancelled' THEN 'stopped' ELSE j.state \
             END, 'started_by', j.started_by, 'by_hand', j.by_hand,
    'event_type', coalesce(j.payload->'event'->>'type', CASE WHEN j.kind = 'webhook' \
             THEN j.payload->>'type' END), 'event_id', j.event_id, 'received_id', \
             j.payload->'received', 'again_of', j.again_of, 'attempts', j.attempts,
    'status', j.result->'status', 'ms', j.duration_ms, 'error', j.error, 'created_at', \
             j.created_at, 'due', CASE WHEN j.state = 'waiting' THEN extract(epoch FROM \
             j.due_at)::float8 END)";
/// Where a job is read from. A message's target is an endpoint's id; people know it by its name.
const FROM: &str = "FROM pb.jobs j LEFT JOIN fn.endpoints e ON j.kind = \
             'webhook' AND e.id = j.target";
/// Every try, with what it logged or was answered.
const TRIES: &str = "(SELECT coalesce(jsonb_agg(jsonb_build_object('at', t.at, \
             'status', t.status, 'error', t.error, 'failed', t.error IS NOT NULL, 'answer', \
             nullif(t.answer, ''), 'ms', t.ms,
    'logs', (SELECT coalesce(jsonb_agg(jsonb_build_array(l->>'level', l->>'message')), \
             '[]') FROM jsonb_array_elements(CASE jsonb_typeof(t.logs) WHEN 'array' THEN \
             t.logs ELSE '[]' END) l)) ORDER BY t.id), '[]') FROM fn.tries t WHERE t.job = \
             j.id)";
/// What a job was given, by what it is: a message, an event, a call that was put off, or plain data.
const BODY: &str = "CASE WHEN j.kind = 'webhook' THEN jsonb_build_object('id', \
             j.payload->>'id', 'type', j.payload->>'type', 'time', j.payload->'timestamp', \
             'data', j.payload->'data')
    WHEN j.payload ? 'event' THEN j.payload->'event' WHEN j.payload ? 'request' THEN \
             j.payload->'request' WHEN j.payload ? 'received' THEN NULL ELSE j.payload->'data' \
             END";

/// The latest jobs that fit the page's filters, and how many wait in all.
pub async fn list(studio: &Studio, kind: &str, query: &Asked) -> Result<Answer> {
    let state = asked(query, "state").map(|v| if v == "stopped" { "cancelled" } else { v });
    let limit = number(query, "limit", 100, 1, 1000);
    let data = studio
        .rows(
            &format!(
                "SELECT {JOB} {FROM} WHERE j.kind = $1 AND ($2::text IS NULL \
             OR j.state = $2) AND ($3::text IS NULL OR j.payload->>'schedule' = $3) AND \
             ($4::text IS NULL OR e.name = $4 OR j.target = $4)
                AND ($5::text IS NULL OR j.started_by = 'webhook:' || $5) ORDER BY j.id \
             DESC LIMIT $6"
            ),
            &[
                &kind,
                &state,
                &asked(query, "trigger"),
                &asked(query, "webhook").or(asked(query, "target")),
                &asked(query, "source"),
                &limit,
            ],
        )
        .await?;
    let waiting: i64 = studio
        .db()
        .await?
        .query_one(
            "SELECT count(*) FROM pb.jobs WHERE kind = $1 AND state = 'waiting'",
            &[&kind],
        )
        .await?
        .get(0);
    Ok(json!({"data": data, "waiting": waiting}).into())
}

/// Jobs over the last hours, in about fifty steps, for a chart.
pub async fn timeline(studio: &Studio, kind: &str, query: &Asked) -> Result<Answer> {
    let (step, hours) = steps(query);
    let data = studio
        .rows(
            "SELECT jsonb_build_object('t', t, 'total', n, 'failed', \
             bad) FROM (SELECT (floor(extract(epoch FROM j.created_at) / $1::float8) * \
             $1::float8)::bigint t, count(*) n, count(*) FILTER (WHERE j.state = 'failed') bad \
             FROM pb.jobs j LEFT JOIN fn.endpoints e ON e.id = j.target
                WHERE j.kind = $2 AND j.created_at >= now() - make_interval(hours => $3) \
             AND ($4::text IS NULL OR j.target = $4 OR e.name = $4) GROUP BY 1) x ORDER BY t",
            &[
                &(step as f64),
                &kind,
                &hours,
                &asked(query, "webhook").or(asked(query, "target")),
            ],
        )
        .await?;
    Ok(json!({"step": step, "data": data}).into())
}

/// How far back a chart goes and how wide each of its steps is: `(seconds of a step, hours)`.
pub fn steps(query: &Asked) -> (i64, i32) {
    let hours = number(query, "hours", 24, 1, 24 * 30);
    (hours * 3600 / 48, hours as i32)
}
/// One job, with its tries, what it was given, and the jobs that ran it again.
pub async fn one(studio: &Studio, kind: &str, id: &str) -> Result<Value> {
    let replays = "(SELECT coalesce(jsonb_agg(jsonb_build_object('id', a.id, \
             'state', CASE a.state WHEN 'cancelled' THEN 'stopped' ELSE a.state END, \
             'created_at', a.created_at) ORDER BY a.id DESC), '[]') FROM pb.jobs a WHERE \
             a.again_of = j.id)";
    let sql = format!(
        "SELECT {JOB} || jsonb_build_object('tries', {TRIES}, \
             'replays', {replays}, 'body', {BODY}) {FROM} WHERE j.id = $1 AND j.kind = $2"
    );
    studio
        .row(&sql, &[&id, &kind])
        .await?
        .ok_or_else(|| Error::not_found("There is no such run. Only the latest are kept."))
}

/// The runs a received message started, newest first.
pub async fn of_received(studio: &Studio, id: &str) -> Result<Vec<Value>> {
    studio
        .rows(
            &format!(
                "SELECT {JOB} || jsonb_build_object('tries', {TRIES}, \
             'body', j.payload->'event'->'data') {FROM} WHERE j.kind = 'function' AND \
             j.payload->>'received' = $1 ORDER BY j.id DESC LIMIT 50"
            ),
            &[&id],
        )
        .await
}
