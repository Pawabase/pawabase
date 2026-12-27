//! What ran: the calls someone waited for and what ran on its own, together.

use crate::engine::Json;
use crate::engine::Maybe;
use ax1s_http::{Query, Status, get, post};
use std::sync::Arc;

use crate::engine::app::audit;
use crate::engine::{Admin, App, Error, Result};
use chrono::{DateTime, TimeDelta, Utc};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::functions::queue;
use crate::functions::queue::RUN_JOB;
use crate::functions::state::of;
use crate::functions::store::page::{Filters, Page};

/// The most that is run again at once.
const MOST: i64 = 1000;

/// Both kinds of run as one table. Their ids sort by time, and each has an index by them.
const RUNS: &str = "SELECT id, 'call' AS kind, function AS target, CASE WHEN \
             failed THEN 'failed' ELSE 'done' END AS state, 'call' AS started_by, 1 AS \
             attempts, 1 AS max_attempts, ms AS duration_ms, error, at AS created_at, at AS \
             due_at, at AS started_at, at AS finished_at, status FROM fn.calls
    UNION ALL SELECT id, 'job', target, state, started_by, attempts, max_attempts, \
             duration_ms, error, created_at, due_at, started_at, finished_at, \
             (result->>'status')::int FROM pb.jobs WHERE kind = 'function'";
/// What a list can be narrowed to.
#[derive(Deserialize)]
pub struct Which {
    pub function: Option<String>,
    pub state: Option<String>,
    pub started_by: Option<String>,
    pub since: Option<DateTime<Utc>>,
}
/// Which failed runs to run again.
#[derive(Deserialize, Default)]
pub struct Failed {
    pub function: Option<String>,
    pub since: Option<DateTime<Utc>>,
}
/// `GET …/runs`: a page of them, newest first.
#[get("/functions/v1/manage/runs")]
pub async fn list(
    app: Arc<App>,
    _: Admin,
    Query(page): Query<Page>,
    Query(which): Query<Which>,
) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("r.target = $", which.function);
    filters.add("r.state = $", which.state);
    // `webhook` means any of them
    filters.add("split_part(r.started_by, ':', 1) = $", which.started_by);
    filters.add("r.created_at >= $", which.since);
    Ok(Json(
        page.of(
            &app.db().await?,
            &format!("SELECT r.id, to_jsonb(r) AS row FROM ({RUNS}) r WHERE {{}}"),
            "id DESC",
            &filters,
        )
        .await?,
    ))
}

/// `GET …/runs/{id}`: one, with its logs and, for a queued one, what it was given.
#[get("/functions/v1/manage/runs/{id}")]
pub async fn one(app: Arc<App>, _: Admin, id: String) -> Result<Json<Value>> {
    let client = app.db().await?;
    let sql = format!(
        "SELECT to_jsonb(r) || CASE WHEN r.kind = 'job' THEN (SELECT \
             jsonb_build_object('payload', j.payload, 'result', j.result, 'logs', j.logs, \
             'event_id', j.event_id) FROM pb.jobs j WHERE j.id = r.id)
        ELSE (SELECT jsonb_build_object('payload', NULL, 'result', NULL, 'logs', c.logs, \
             'method', c.method, 'path', c.path, 'version', c.version, 'actor', c.actor) FROM \
             fn.calls c WHERE c.id = r.id) END FROM ({RUNS}) r WHERE r.id = $1"
    );
    Ok(Json(
        client
            .query_opt(&sql, &[&id])
            .await?
            .ok_or_else(|| Error::not_found("There is no such run."))?
            .get(0),
    ))
}

/// `POST …/runs/{id}/replay`: runs a queued one again, with the same data.
#[post("/functions/v1/manage/runs/{id}/replay")]
pub async fn replay(app: Arc<App>, ctx: Admin, id: String) -> Result<(Status, Json<Value>)> {
    let client = app.db().await?;
    if client.query_opt("SELECT 1 FROM fn.calls WHERE id = $1", &[&id]).await?.is_some() {
        return Err(Error::conflict(
            "Someone waited for this call. What it was sent is not kept, \
             so it cannot be run again.",
        )
        .code("not_kept"));
    }
    let made = queue::again(&client, RUN_JOB, &id, false).await?;
    audit(&client, &ctx, "run.replayed", &id, json!({"as": made})).await?;
    app.jobs.wake();
    Ok((Status::ACCEPTED, Json(json!({"id": made}))))
}

/// `POST …/runs/{id}/cancel`: takes it out of the queue, or stops it.
#[post("/functions/v1/manage/runs/{id}/cancel")]
pub async fn cancel(app: Arc<App>, ctx: Admin, id: String) -> Result<Json<Value>> {
    queue::cancel(&app, &id, RUN_JOB).await?;
    audit(&app.db().await?, &ctx, "run.cancelled", &id, json!({})).await?;
    Ok(Json(json!({"id": id, "state": "cancelled"})))
}

/// Every run that failed since then (a day ago) and was not run again this way yet.
#[post("/functions/v1/manage/runs/replay-failed")]
pub async fn replay_failed(
    app: Arc<App>,
    ctx: Admin,
    Maybe(asked): Maybe<Failed>,
) -> Result<(Status, Json<Value>)> {
    let asked = asked.unwrap_or_default();
    let since = asked.since.unwrap_or_else(|| Utc::now() - TimeDelta::days(1));
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let rows = tx
        .query(
            "SELECT j.id FROM pb.jobs j WHERE j.kind = 'function' AND \
             j.state = 'failed' AND j.finished_at >= $1 AND ($2::text IS NULL OR j.target = \
             $2)
        AND NOT EXISTS (SELECT 1 FROM pb.jobs again WHERE again.kind = j.kind AND \
             again.target = j.target AND again.unique_key = 'replay:' || j.id) ORDER BY j.id \
             LIMIT $3",
            &[&since, &asked.function, &MOST],
        )
        .await?;
    let ids: Vec<String> = rows.iter().map(|r| r.get(0)).collect();
    let made =
        futures::future::try_join_all(ids.iter().map(|id| queue::again(&tx, RUN_JOB, id, true)))
            .await?;
    let count = made.iter().flatten().count();
    audit(
        &tx,
        &ctx,
        "runs.replayed",
        asked.function.as_deref().unwrap_or_default(),
        json!({"since": since, "count": count}),
    )
    .await?;
    tx.commit().await?;
    app.jobs.wake();
    Ok((Status::ACCEPTED, Json(json!({"count": count}))))
}

/// `GET …/stats`: the numbers at the top of Studio's page, and whether the process is up.
#[get("/functions/v1/manage/stats")]
pub async fn stats(app: Arc<App>, _: Admin) -> Result<Json<Value>> {
    let sql = "SELECT jsonb_build_object(
        'waiting', (SELECT count(*) FROM pb.jobs WHERE state = 'waiting' AND kind IN \
             ('function', 'webhook')), 'running', (SELECT count(*) FROM pb.jobs WHERE state = \
             'running' AND kind IN ('function', 'webhook')),
        'done_today', (SELECT count(*) FROM pb.jobs WHERE state = 'done' AND kind IN \
             ('function', 'webhook') AND finished_at >= date_trunc('day', now())),
        'failed_today', (SELECT count(*) FROM pb.jobs WHERE state = 'failed' AND kind IN \
             ('function', 'webhook') AND finished_at >= date_trunc('day', now())),
        'functions', (SELECT count(*) FROM fn.functions),
        'calls', (SELECT jsonb_build_object('today', count(*), 'failed_today', count(*) \
             FILTER (WHERE failed), 'ms_median', percentile_disc(0.5) WITHIN GROUP (ORDER BY \
             ms), 'ms_p95', percentile_disc(0.95) WITHIN GROUP (ORDER BY ms)) FROM fn.calls \
             WHERE at >= date_trunc('day', now())))";
    let mut stats: Value = app.db().await?.query_one(sql, &[]).await?.get(0);
    stats["process"] = of(&app)?.runtime.state().map_or(
        json!({"up": false}),
        |(pid, running)| json!({"up": true, "pid": pid, "running": running}),
    );
    Ok(Json(stats))
}
