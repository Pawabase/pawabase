//! `pb.jobs` as a store of `ax1s-queue`.
//!
//! A job is `waiting`, then `running`, then `done` or `failed`; a failed try goes back to
//! `waiting` with a later `due_at`. Unlike the package's own table, this one keeps what is done,
//! with its result: it is the history that Studio shows. Pushing, looking and replaying go straight
//! to the table, next to what they belong to, so only what a worker needs is here.

use std::{collections::HashSet, sync::Arc, time::Duration};

use ax1s_core::{Error, Id};
use ax1s_db::{Db, Executor, Record, sql};
use ax1s_queue::{
    Counts, Signal, Store,
    store::{Batch, Claim, Entry, NewJob, Outcome, Pending, Pushed, Settled, Taken, Wanted},
};
use serde_json::{Value, json};

use super::{Job, held::Held};

/// What a job is kept with when its server died in its last try.
const LOST: &str = "The server stopped while it was running.";

pub struct Table {
    pub db: Db,
    pub bell: Signal,
    pub held: Arc<Held>,
}

impl Store for Table {
    fn take<'a>(&'a self, wanted: Wanted<'a>) -> Pending<'a, Batch> {
        Box::pin(async move {
            let (kinds, most) = (wanted.names, wanted.limit as i64);
            let lease = wanted.lease.as_secs_f64();
            // SKIP LOCKED: servers that look at the same moment each take others. A job whose
            // server died is still "running", but its lock ran out.
            let rows = self
                .db
                .all::<Record>(sql!(
                    "WITH worn AS (
                        UPDATE pb.jobs SET state = 'failed', error = {LOST}, finished_at = now(),
                            locked_until = NULL
                        WHERE state = 'running' AND locked_until < now() AND kind = ANY({kinds})
                            AND attempts >= max_attempts
                    ), due AS (
                        SELECT id, due_at FROM pb.jobs
                        WHERE state = 'waiting' AND due_at <= now() AND kind = ANY({kinds})
                        ORDER BY due_at LIMIT {most} FOR UPDATE SKIP LOCKED
                    ), lost AS (
                        SELECT id, due_at FROM pb.jobs
                        WHERE state = 'running' AND locked_until < now() AND kind = ANY({kinds})
                            AND attempts < max_attempts
                        ORDER BY locked_until LIMIT {most} FOR UPDATE SKIP LOCKED
                    ), next AS (
                        SELECT id FROM (SELECT * FROM due UNION ALL SELECT * FROM lost) both_of_them
                        ORDER BY due_at LIMIT {most}
                    )
                    UPDATE pb.jobs j SET state = 'running', attempts = attempts + 1,
                        started_at = now(), locked_until = now() + make_interval(secs => {lease})
                    FROM next WHERE j.id = next.id
                    RETURNING j.id, j.kind, j.target, j.payload, j.started_by, j.event_id, j.depth,
                        j.attempts, j.max_attempts, j.created_at"
                ))
                .await?;
            let jobs = rows.iter().filter_map(|row| self.taken(row)).collect();
            Ok(Batch { jobs, next: None })
        })
    }

    fn settle<'a>(&'a self, ended: &'a [Settled]) -> Pending<'a> {
        Box::pin(async move {
            let ends = Value::Array(ended.iter().map(|end| self.end(end)).collect());
            // `attempts` too: when the lock ran out and another server began again, the end of
            // this try no longer counts.
            self.db
                .run(sql!(
                    "UPDATE pb.jobs j SET state = e.state, result = e.result, logs = e.logs,
                        error = e.error, duration_ms = e.ms, locked_until = NULL,
                        attempts = j.attempts - e.back,
                        due_at = CASE WHEN e.state = 'waiting'
                            THEN now() + make_interval(secs => e.wait) ELSE j.due_at END,
                        finished_at = CASE WHEN e.state = 'waiting' THEN NULL ELSE now() END
                    FROM jsonb_to_recordset({ends}) AS e(id text, turn int, state text,
                        result jsonb, logs jsonb, error text, ms int, wait float8, back int)
                    WHERE j.id = e.id AND j.state = 'running' AND j.attempts = e.turn"
                ))
                .await?;
            for end in ended {
                self.held.remove(end.claim.id, end.claim.turn);
            }
            Ok(())
        })
    }

    fn extend<'a>(&'a self, claims: &'a [Claim], lease: Duration) -> Pending<'a, Vec<Claim>> {
        Box::pin(async move {
            let ids: Vec<String> = claims.iter().map(|claim| claim.id.to_string()).collect();
            let turns: Vec<i32> = claims.iter().map(|claim| claim.turn as i32).collect();
            let ours: HashSet<String> = self
                .db
                .all::<Record>(sql!(
                    "UPDATE pb.jobs j SET locked_until = now() + make_interval(secs => {lease.as_secs_f64()})
                    FROM unnest({ids}::text[], {turns}::int[]) AS c(id, turn)
                    WHERE j.id = c.id AND j.state = 'running' AND j.attempts = c.turn
                    RETURNING j.id"
                ))
                .await?
                .iter()
                .map(|row| row.get(0))
                .collect();
            let gone = |claim: &&Claim| !ours.contains(&claim.id.to_string());
            let lost: Vec<Claim> = claims.iter().filter(gone).copied().collect();
            for claim in &lost {
                self.held.remove(claim.id, claim.turn);
            }
            Ok(lost)
        })
    }

    fn signal(&self) -> Signal {
        self.bell.clone()
    }

    fn push(&self, _: Vec<NewJob>) -> Pending<'_, Vec<Pushed>> {
        elsewhere()
    }

    fn find(&self, _: Id) -> Pending<'_, Option<Entry>> {
        elsewhere()
    }

    fn failed(&self, _: Option<Id>, _: usize) -> Pending<'_, Vec<Entry>> {
        elsewhere()
    }

    fn replay(&self, _: Id) -> Pending<'_, bool> {
        elsewhere()
    }

    fn replay_all(&self) -> Pending<'_, u64> {
        elsewhere()
    }

    fn forget(&self, _: Id) -> Pending<'_, bool> {
        elsewhere()
    }

    fn cancel(&self, _: Id) -> Pending<'_, bool> {
        elsewhere()
    }

    fn clear(&self) -> Pending<'_, u64> {
        elsewhere()
    }

    fn counts(&self) -> Pending<'_, Counts> {
        elsewhere()
    }
}

/// No worker asks for these.
fn elsewhere<'a, T: Send + 'a>() -> Pending<'a, T> {
    Box::pin(async { Err(Error::internal("Ask the table pb.jobs for this.")) })
}

impl Table {
    fn taken(&self, row: &Record) -> Option<Taken> {
        let text: String = row.get(0);
        let Ok(id) = text.parse::<Id>() else {
            // Its lock runs out until it had all its tries.
            tracing::error!(job = text, "this is no id of a job");
            return None;
        };
        let job = Job {
            id: text,
            kind: row.get(1),
            target: row.get(2),
            payload: row.get(3),
            started_by: row.get(4),
            event_id: row.get(5),
            depth: row.get(6),
            attempt: row.get(7),
            max_attempts: row.get(8),
            created_at: row.get(9),
        };
        let taken = Taken {
            claim: Claim { id, turn: job.attempt as u32 },
            name: job.kind.clone().into(),
            payload: String::new(), // the handler gets the whole job from `held`
            attempt: job.attempt as u32,
            tries: job.max_attempts.max(1) as u32,
            timeout: None,
        };
        self.held.add(id, job);
        Some(taken)
    }

    /// How a try ended, as a row for the table.
    fn end(&self, Settled { claim, outcome }: &Settled) -> Value {
        let (state, wait, error, back) = match outcome {
            Outcome::Done => ("done", 0.0, None, 0),
            Outcome::Retry { wait, error } => ("waiting", wait.as_secs_f64(), Some(error), 0),
            Outcome::Failed { error } => ("failed", 0.0, Some(error), 0),
            Outcome::Returned => ("waiting", 0.0, None, 1),
        };
        self.held.look(claim.id, |ms, said| {
            // The worker shortens errors; the handler's own is whole.
            let error =
                error.map(|short| said.and_then(|said| said.error.as_ref()).unwrap_or(short));
            let mut row = json!({
                "id": claim.id.to_string(), "turn": claim.turn, "state": state,
                "result": said.and_then(|said| said.result.as_ref()),
                "logs": said.and_then(|said| said.logs.as_ref()),
                "error": error, "ms": ms, "wait": wait, "back": back,
            });
            without_nul(&mut row);
            row
        })
    }
}

/// Postgres keeps no NUL in text. One of them must not hold up the ends of all other jobs.
fn without_nul(value: &mut Value) {
    match value {
        Value::String(text) => text.retain(|c| c != '\0'),
        Value::Array(items) => items.iter_mut().for_each(without_nul),
        Value::Object(fields) => {
            if fields.keys().any(|name| name.contains('\0')) {
                let all = std::mem::take(fields).into_iter();
                *fields = all.map(|(name, value)| (name.replace('\0', ""), value)).collect();
            }
            fields.values_mut().for_each(without_nul);
        }
        _ => {}
    }
}
