//! One queue, in Postgres, for everything nobody waits for: functions, webhooks, email. Tried again when it fails, and kept as history.
//!
//! A job runs at least once: when the server dies between the work and writing it down, it runs again.

use std::{collections::HashMap, sync::{Arc, RwLock, atomic::{AtomicUsize, Ordering}}, time::{Duration, Instant}};
use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use serde_json::Value;
use tokio::sync::Notify;
use crate::{App, Result};

/// The longest a job may take; after it another try may start.
pub const LONGEST: Duration = Duration::from_secs(300);
/// Seconds before each new try.
const WAITS: [i64; 7] = [10, 30, 120, 600, 1800, 7200, 21600];

#[derive(Clone, Debug)]
pub struct NewJob {
    pub kind: &'static str, pub target: String, pub payload: Value, pub started_by: String, pub event_id: Option<String>, pub depth: i32,
    /// With one, the same thing is only queued once.
    pub unique_key: Option<String>, pub due_at: Option<DateTime<Utc>>, pub max_attempts: i32,
}
impl NewJob {
    pub fn new(kind: &'static str, target: impl Into<String>, payload: Value) -> Self {
        Self { kind, target: target.into(), payload, started_by: "queue".into(), event_id: None, depth: 0, unique_key: None, due_at: None, max_attempts: 5 }
    }
}
#[derive(Clone, Debug)]
pub struct Job { pub id: String, pub kind: String, pub target: String, pub payload: Value, pub started_by: String, pub event_id: Option<String>, pub depth: i32, pub attempt: i32, pub max_attempts: i32, pub created_at: DateTime<Utc> }
#[derive(Debug, Default)]
pub struct Outcome { pub ok: bool, pub result: Option<Value>, pub logs: Option<Value>, pub error: Option<String>, /// Trying again would not help.
    pub give_up: bool, pub again_in: Option<Duration> }
impl Outcome {
    pub fn done(result: Option<Value>) -> Self { Self { ok: true, result, ..Self::default() } }
    pub fn failed(error: impl Into<String>) -> Self { Self { error: Some(error.into()), ..Self::default() } }
}
#[async_trait::async_trait]
pub trait Handler: Send + Sync { async fn run(&self, app: &Arc<App>, job: &Job) -> Outcome; }

pub struct Jobs { wake: Notify, handlers: RwLock<HashMap<&'static str, Arc<dyn Handler>>>, running: AtomicUsize, at_once: usize }
impl Jobs {
    pub fn new(at_once: usize) -> Self { Self { wake: Notify::new(), handlers: RwLock::default(), running: AtomicUsize::new(0), at_once } }
    pub fn handle(&self, kind: &'static str, handler: impl Handler + 'static) { self.handlers.write().unwrap().insert(kind, Arc::new(handler)); }
    pub fn wake(&self) { self.wake.notify_one(); }

    /// Puts a job in the queue; pass a transaction to queue it only if that goes through. Gives back its id, or nothing when it was there already.
    /// Call [`Jobs::wake`] once it is committed.
    pub async fn enqueue(client: &impl GenericClient, job: &NewJob) -> Result<Option<String>> {
        let id = crate::id();
        let sql = "INSERT INTO pb.jobs (id, kind, target, payload, started_by, event_id, depth, unique_key, due_at, max_attempts)
                   VALUES ($1, $2, $3, $4, $5, $6, $7, $8, coalesce($9, now()), $10) ON CONFLICT (kind, target, unique_key) WHERE unique_key IS NOT NULL DO NOTHING";
        let made = client.execute(&client.prepare_cached(sql).await?, &[&id, &job.kind, &job.target, &job.payload, &job.started_by, &job.event_id, &job.depth, &job.unique_key, &job.due_at, &job.max_attempts]).await?;
        Ok((made == 1).then_some(id))
    }

    pub async fn run(app: Arc<App>) {
        loop {
            let free = app.jobs.at_once.saturating_sub(app.jobs.running.load(Ordering::Acquire));
            let taken = if free == 0 { 0 } else {
                match Self::take(&app, free as i64).await { Ok(n) => n, Err(error) => { tracing::error!(error = %format!("{error:#}"), "the queue could not be read; trying again"); tokio::time::sleep(Duration::from_secs(2)).await; 0 } }
            };
            if taken > 0 && taken == free { app.jobs.wake.notified().await; continue; }
            let _ = tokio::time::timeout(Duration::from_millis(1000), app.jobs.wake.notified()).await;
        }
    }
    async fn take(app: &Arc<App>, most: i64) -> anyhow::Result<usize> {
        let kinds: Vec<&str> = app.jobs.handlers.read().unwrap().keys().copied().collect();
        let client = app.db().await?;
        // one whose server died has a lock that ran out
        let sql = "WITH due AS (SELECT id, due_at FROM pb.jobs WHERE state = 'waiting' AND due_at <= now() AND kind = ANY($2) ORDER BY due_at LIMIT $1 FOR UPDATE SKIP LOCKED),
                     lost AS (SELECT id, due_at FROM pb.jobs WHERE state = 'running' AND locked_until < now() AND kind = ANY($2) ORDER BY locked_until LIMIT $1 FOR UPDATE SKIP LOCKED),
                     next AS (SELECT id FROM (SELECT * FROM due UNION ALL SELECT * FROM lost) both_of_them ORDER BY due_at LIMIT $1)
                   UPDATE pb.jobs j SET state = 'running', attempts = attempts + 1, started_at = now(), locked_until = now() + make_interval(secs => $3)
                   FROM next WHERE j.id = next.id RETURNING j.id, j.kind, j.target, j.payload, j.started_by, j.event_id, j.depth, j.attempts, j.max_attempts, j.created_at";
        let rows = client.query(&client.prepare_cached(sql).await?, &[&most, &kinds, &(LONGEST.as_secs_f64() + 30.0)]).await?;
        for row in &rows {
            let job = Job { id: row.get(0), kind: row.get(1), target: row.get(2), payload: row.get(3), started_by: row.get(4), event_id: row.get(5), depth: row.get(6), attempt: row.get(7), max_attempts: row.get(8), created_at: row.get(9) };
            let Some(handler) = app.jobs.handlers.read().unwrap().get(job.kind.as_str()).cloned() else { continue };
            app.jobs.running.fetch_add(1, Ordering::AcqRel);
            let app = app.clone();
            tokio::spawn(async move {
                let started = Instant::now();
                let run = { let (app, job) = (app.clone(), job.clone()); tokio::spawn(async move { handler.run(&app, &job).await }) };
                let stop = run.abort_handle();
                let outcome = match tokio::time::timeout(LONGEST, run).await { Ok(Ok(outcome)) => outcome, Ok(Err(error)) => Outcome::failed(format!("It crashed: {error}")), Err(_) => { stop.abort(); Outcome::failed("It took too long.") } };
                for wait in [0u64, 1, 5] {
                    tokio::time::sleep(Duration::from_secs(wait)).await;
                    match Self::finish(&app, &job, &outcome, started.elapsed()).await { Ok(()) => break, Err(error) => tracing::error!(job = job.id, error = %format!("{error:#}"), "a job's end could not be written down") }
                }
                app.jobs.running.fetch_sub(1, Ordering::AcqRel);
                app.jobs.wake();
            });
        }
        Ok(rows.len())
    }
    async fn finish(app: &App, job: &Job, outcome: &Outcome, took: Duration) -> anyhow::Result<()> {
        let again = !outcome.ok && !outcome.give_up && job.attempt < job.max_attempts;
        let state = if outcome.ok { "done" } else if again { "waiting" } else { "failed" };
        let planned = WAITS[(job.attempt.max(1) as usize - 1).min(WAITS.len() - 1)] as f64;
        let wait = outcome.again_in.map_or(planned * rand::random_range(0.9..1.2), |d| d.as_secs_f64());
        let client = app.db().await?;
        client.execute("UPDATE pb.jobs SET state = $2, result = $3, logs = $4, error = $5, duration_ms = $6, locked_until = NULL,
                          due_at = CASE WHEN $2 = 'waiting' THEN now() + make_interval(secs => $7) ELSE due_at END, finished_at = CASE WHEN $2 = 'waiting' THEN NULL ELSE now() END
                        WHERE id = $1 AND state = 'running' AND attempts = $8",
            &[&job.id, &state, &outcome.result, &outcome.logs, &outcome.error, &(took.as_millis() as i32), &wait, &job.attempt]).await?;
        Ok(())
    }
    /// Lets go of what is old. Failures are kept longer, to be looked at and run again.
    pub async fn sweep(app: &App) -> anyhow::Result<()> {
        let client = app.db().await?;
        client.batch_execute("DELETE FROM pb.jobs WHERE finished_at < now() - CASE WHEN state = 'failed' THEN interval '30 days' ELSE interval '7 days' END;
            DELETE FROM pb.events WHERE sent_at < now() - interval '7 days'; DELETE FROM pb.revoked WHERE until < now(); DELETE FROM pb.audit WHERE at < now() - interval '90 days'").await?;
        Ok(())
    }
}
