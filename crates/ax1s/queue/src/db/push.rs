//! Pushing into a database.

use super::{Database, words::fill};
use crate::{
    Result,
    store::{NewJob, Pushed, When, millis, whole},
};
use ax1s_core::{Error, Id};
use ax1s_db::{Engine, Executor, Tx};
use serde::Serialize;
use std::{collections::HashMap, time::Duration};

/// How many jobs, and how many bytes of them, go in one statement.
const BATCH: usize = 1000;
const BYTES: usize = 4 * 1024 * 1024;
/// How often a push is tried when another change was in its way.
const TRIES: u32 = 8;

#[derive(Serialize)]
struct Row<'a> {
    id: Id,
    queue: &'a str,
    name: &'a str,
    /// The first place goes first, so it is the priority turned around.
    place: i32,
    tries: u32,
    timeout: Option<i64>,
    unique_key: Option<&'a str>,
    payload: &'a str,
    wait: i64,
    start: Option<i64>,
}

impl<'a> Row<'a> {
    fn new(job: &'a NewJob) -> Self {
        let (wait, start) = match job.when {
            When::Now => (0, None),
            When::In(wait) => (whole(wait), None),
            When::At(time) => (0, Some(millis(time))),
        };
        Self {
            id: job.id,
            queue: &job.queue,
            name: &job.name,
            place: -i32::from(job.priority),
            tries: job.tries,
            timeout: job.timeout.map(whole),
            unique_key: job.unique.as_deref(),
            payload: &job.payload,
            wait,
            start,
        }
    }
}

/// The jobs in pieces that are not too much for one statement.
fn pieces(jobs: &[NewJob]) -> Vec<&[NewJob]> {
    let (mut pieces, mut from, mut bytes) = (Vec::new(), 0, 0);
    for (i, job) in jobs.iter().enumerate() {
        if i > from && (i - from == BATCH || bytes + job.payload.len() > BYTES) {
            pieces.push(&jobs[from..i]);
            (from, bytes) = (i, 0);
        }
        bytes += job.payload.len();
    }
    pieces.push(&jobs[from..]);
    pieces
}

impl Database {
    pub(super) async fn push_all(&self, jobs: Vec<NewJob>) -> Result<Vec<Pushed>> {
        let pieces = pieces(&jobs);
        // MySQL takes two statements to push a unique key.
        let keys = jobs.iter().any(|job| job.unique.is_some());
        let alone = pieces.len() == 1 && !(keys && self.db.engine() == Engine::MySql);
        let mut tries = 1;
        loop {
            let pushed = if alone {
                self.push_piece(&self.db, &jobs).await
            } else {
                self.db.transaction(async |tx| self.push_pieces(&tx, &pieces).await).await
            };
            match pushed {
                Err(error) if error.code_str() == "retry" && tries < TRIES => {
                    tokio::time::sleep(Duration::from_millis(fastrand::u64(1..10 << tries))).await;
                    tries += 1;
                }
                pushed => {
                    self.wake_for(soonest(&jobs));
                    return pushed;
                }
            }
        }
    }

    pub(super) async fn push_tx(&self, tx: &Tx, jobs: Vec<NewJob>) -> Result<Vec<Pushed>> {
        let pushed = self.push_pieces(tx, &pieces(&jobs)).await?;
        let (waking, soonest) = (self.waking.clone(), soonest(&jobs));
        tx.after_commit(move || waking.wake_for(soonest));
        Ok(pushed)
    }

    async fn push_pieces(&self, tx: &Tx, pieces: &[&[NewJob]]) -> Result<Vec<Pushed>> {
        let mut pushed = Vec::new();
        for piece in pieces {
            pushed.append(&mut self.push_piece(tx, piece).await?);
        }
        Ok(pushed)
    }

    async fn push_piece(&self, db: &dyn Executor, jobs: &[NewJob]) -> Result<Vec<Pushed>> {
        // Of two jobs with one key in the same push, only the first goes to the database.
        let mut keys: HashMap<&str, Id> = HashMap::new();
        let rows: Vec<Row> = jobs
            .iter()
            .filter(|job| match job.unique.as_deref() {
                Some(key) => *keys.entry(key).or_insert(job.id) == job.id,
                None => true,
            })
            .map(Row::new)
            .collect();
        let json = serde_json::to_string(&rows)?;
        if keys.is_empty() {
            db.run(fill(&self.words.push, &[&json])).await?;
            return Ok(jobs.iter().map(|job| Pushed { id: job.id, duplicate: false }).collect());
        }

        let push = fill(&self.words.push_unique, &[&json]);
        let there: Vec<(Id, Option<String>)> = if self.db.engine() == Engine::MySql {
            db.run(push).await?;
            let keys: Vec<_> = keys.keys().map(|key| serde_json::json!({ "id": key })).collect();
            db.all(fill(&self.words.same_keys, &[&serde_json::to_string(&keys)?])).await?
        } else {
            db.all(push).await?
        };
        let there: HashMap<&str, Id> =
            there.iter().filter_map(|(id, key)| Some((key.as_deref()?, *id))).collect();
        jobs.iter()
            .map(|job| {
                let Some(key) = job.unique.as_deref() else {
                    return Ok(Pushed { id: job.id, duplicate: false });
                };
                let gone = || Error::internal("The database lost a job it just took.");
                let id = *there.get(key).ok_or_else(gone)?;
                Ok(Pushed { id, duplicate: id != job.id })
            })
            .collect()
    }
}

/// How long until the first of these is due.
fn soonest(jobs: &[NewJob]) -> Duration {
    let wait = |job: &NewJob| match job.when {
        When::Now => Duration::ZERO,
        When::In(wait) => wait,
        When::At(time) => time.duration_since(std::time::SystemTime::now()).unwrap_or_default(),
    };
    jobs.iter().map(wait).min().unwrap_or_default()
}
