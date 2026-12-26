//! The table behind the queue, `pb.jobs`.
//!
//! A job is `waiting`, then `running`, then `done` or `failed`; a failed try goes back to
//! `waiting` with a later `due_at`.

use std::time::Duration;

use deadpool_postgres::GenericClient;

use super::{Job, Jobs, LONGEST, NewJob, Outcome};
use crate::{App, Result};

/// Seconds before each new try.
const WAITS: [i64; 7] = [10, 30, 120, 600, 1800, 7200, 21600];
/// Seconds a job stays locked beyond [`LONGEST`], to write down how it ended.
const GRACE: f64 = 30.0;

impl Jobs {
    /// Puts a job in the queue; pass a transaction to queue it only if that goes through. Gives
    /// back its id, or nothing when it was there already.
    ///
    /// Call [`Jobs::wake`] once it is committed.
    pub async fn enqueue(client: &impl GenericClient, job: &NewJob) -> Result<Option<String>> {
        let id = crate::id();
        let statement = client
            .prepare_cached(
                "INSERT INTO pb.jobs (id, kind, target, payload, started_by, event_id, depth,
                    unique_key, due_at, max_attempts)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, coalesce($9, now()), $10)
                ON CONFLICT (kind, target, unique_key) WHERE unique_key IS NOT NULL DO NOTHING",
            )
            .await?;
        let made = client
            .execute(
                &statement,
                &[
                    &id,
                    &job.kind,
                    &job.target,
                    &job.payload,
                    &job.started_by,
                    &job.event_id,
                    &job.depth,
                    &job.unique_key,
                    &job.due_at,
                    &job.max_attempts,
                ],
            )
            .await?;
        Ok((made == 1).then_some(id))
    }

    /// Takes up to `most` jobs that are due and marks them as running.
    pub(super) async fn take(app: &App, most: i64) -> anyhow::Result<Vec<Job>> {
        let kinds: Vec<&str> = app.jobs.handlers.read().unwrap().keys().copied().collect();
        let client = app.db().await?;
        // SKIP LOCKED: servers that look at the same moment each take others. A job whose server
        // died is still "running", but its lock ran out: `lost` finds those.
        let statement = client
            .prepare_cached(
                "WITH due AS (
                    SELECT id, due_at FROM pb.jobs
                    WHERE state = 'waiting' AND due_at <= now() AND kind = ANY($2)
                    ORDER BY due_at LIMIT $1 FOR UPDATE SKIP LOCKED
                ), lost AS (
                    SELECT id, due_at FROM pb.jobs
                    WHERE state = 'running' AND locked_until < now() AND kind = ANY($2)
                    ORDER BY locked_until LIMIT $1 FOR UPDATE SKIP LOCKED
                ), next AS (
                    SELECT id FROM (SELECT * FROM due UNION ALL SELECT * FROM lost) both_of_them
                    ORDER BY due_at LIMIT $1
                )
                UPDATE pb.jobs j SET state = 'running', attempts = attempts + 1,
                    started_at = now(), locked_until = now() + make_interval(secs => $3)
                FROM next WHERE j.id = next.id
                RETURNING j.id, j.kind, j.target, j.payload, j.started_by, j.event_id, j.depth,
                    j.attempts, j.max_attempts, j.created_at",
            )
            .await?;
        let locked_for = LONGEST.as_secs_f64() + GRACE;
        let rows = client
            .query(&statement, &[&most, &kinds, &locked_for])
            .await?;
        Ok(rows
            .iter()
            .map(|row| Job {
                id: row.get(0),
                kind: row.get(1),
                target: row.get(2),
                payload: row.get(3),
                started_by: row.get(4),
                event_id: row.get(5),
                depth: row.get(6),
                attempt: row.get(7),
                max_attempts: row.get(8),
                created_at: row.get(9),
            })
            .collect())
    }

    /// Writes down how a try ended, and when the next one is if there is one.
    pub(super) async fn finish(
        app: &App,
        job: &Job,
        outcome: &Outcome,
        took: Duration,
    ) -> anyhow::Result<()> {
        let again = !outcome.ok && !outcome.give_up && job.attempt < job.max_attempts;
        let state = if outcome.ok {
            "done"
        } else if again {
            "waiting"
        } else {
            "failed"
        };
        let tries_before = job.attempt.max(1) as usize - 1;
        let planned = WAITS[tries_before.min(WAITS.len() - 1)] as f64;
        // Not all at the same moment, when many failed together.
        let wait = outcome
            .again_in
            .map_or(planned * rand::random_range(0.9..1.2), |wait| {
                wait.as_secs_f64()
            });
        let client = app.db().await?;
        // `attempts` too: when the lock ran out and another server began again, the end of this
        // try no longer counts.
        client
            .execute(
                "UPDATE pb.jobs SET state = $2, result = $3, logs = $4, error = $5,
                    duration_ms = $6, locked_until = NULL,
                    due_at = CASE WHEN $2 = 'waiting'
                        THEN now() + make_interval(secs => $7) ELSE due_at END,
                    finished_at = CASE WHEN $2 = 'waiting' THEN NULL ELSE now() END
                WHERE id = $1 AND state = 'running' AND attempts = $8",
                &[
                    &job.id,
                    &state,
                    &outcome.result,
                    &outcome.logs,
                    &outcome.error,
                    &(took.as_millis() as i32),
                    &wait,
                    &job.attempt,
                ],
            )
            .await?;
        Ok(())
    }

    /// Lets go of what is old: jobs, and with them events, ended sessions and the audit log.
    /// Failures are kept longer, to be looked at and run again.
    pub async fn sweep(app: &App) -> anyhow::Result<()> {
        let client = app.db().await?;
        client
            .batch_execute(
                "DELETE FROM pb.jobs WHERE finished_at < now()
                    - CASE WHEN state = 'failed' THEN interval '30 days' ELSE interval '7 days' END;
                DELETE FROM pb.events WHERE sent_at < now() - interval '7 days';
                DELETE FROM pb.revoked WHERE until < now();
                DELETE FROM pb.audit WHERE at < now() - interval '90 days'",
            )
            .await?;
        Ok(())
    }
}
