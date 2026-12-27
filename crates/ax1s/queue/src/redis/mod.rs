//! Jobs in Redis, shared by many servers.

mod open;
mod scripts;

pub use open::OpenRedis;

use crate::{
    Signal,
    store::{
        Batch, Claim, Counts, Entry, LOST, NewJob, Outcome, Pending, Pushed, Settled, State, Store,
        Taken, Wanted, When, millis, whole,
    },
};
use ax1s_core::{Error, Id, OrError, Result};
use parking_lot::Mutex;
use redis::{Client, FromRedisValue, Script, ScriptInvocation, aio::ConnectionManager};
use scripts::Scripts;
use std::time::{Duration, SystemTime};
use tokio::task::AbortHandle;

/// How many jobs one script pushes or takes. Redis does nothing else while a script runs.
const BATCH: usize = 1000;
/// What `replay_all` and `clear` do in one step.
const STEP: u64 = 1000;

/// Keeps jobs in Redis 6.2 or newer. Open one with [`Queue::redis`](crate::Queue::redis).
pub struct Redis {
    client: Client,
    connection: ConnectionManager,
    root: String,
    keep_failed: Duration,
    scripts: Scripts,
    signal: Signal,
    listener: Mutex<Option<AbortHandle>>,
}

impl Redis {
    fn new(
        client: Client,
        connection: ConnectionManager,
        root: String,
        keep_failed: Duration,
    ) -> Self {
        let (scripts, signal) = (Scripts::new(), Signal::new());
        Self { client, connection, root, keep_failed, scripts, signal, listener: Mutex::default() }
    }

    /// Runs a script with these values.
    async fn call<T: FromRedisValue>(
        &self,
        script: &Script,
        fill: impl FnOnce(&mut ScriptInvocation<'_>),
    ) -> Result<T> {
        let mut call = script.prepare_invoke();
        call.key(&self.root);
        fill(&mut call);
        // A clone is another handle to the same connection.
        let mut connection = self.connection.clone();
        call.invoke_async(&mut connection).await.or_unavailable("The queue in Redis failed.")
    }

    async fn change(&self, what: &str, about: impl ToString) -> Result<u64> {
        let about = about.to_string();
        self.call(&self.scripts.change, |call| _ = call.arg(what).arg(about)).await
    }

    async fn change_all(&self, what: &str, about: i64) -> Result<u64> {
        let mut total = 0;
        loop {
            let changed = self.change(what, about).await?;
            total += changed;
            if changed < STEP {
                return Ok(total);
            }
        }
    }

    async fn look(&self, what: &str, id: Option<Id>, limit: usize) -> Result<Vec<Entry>> {
        let id = id.map(|id| id.to_string()).unwrap_or_default();
        let rows: Vec<Row> =
            self.call(&self.scripts.look, |call| _ = call.arg(what).arg(id).arg(limit)).await?;
        rows.into_iter().map(entry).collect()
    }

    async fn numbers(&self) -> Result<[i64; 5]> {
        self.call(&self.scripts.counts, |_| {}).await
    }
}

impl Drop for Redis {
    fn drop(&mut self) {
        if let Some(listener) = self.listener.get_mut() {
            listener.abort();
        }
    }
}

type Row = (String, String, String, String, String, i16, u32, u32, String, i64);

fn entry(row: Row) -> Result<Entry> {
    let (id, name, queue, state, payload, priority, attempt, tries, error, due) = row;
    let state = match state.as_str() {
        "ready" => State::Ready,
        "waiting" => State::Waiting,
        "running" => State::Running,
        "failed" => State::Failed,
        other => return Err(Error::internal(format!("A job has the state \"{other}\"."))),
    };
    let due = SystemTime::UNIX_EPOCH + Duration::from_millis(u64::try_from(due).unwrap_or(0));
    let id = id.parse()?;
    Ok(Entry { id, name, queue, state, payload, priority, attempt, tries, error, due })
}

impl Store for Redis {
    fn push(&self, jobs: Vec<NewJob>) -> Pending<'_, Vec<Pushed>> {
        Box::pin(async move {
            let mut pushed = Vec::with_capacity(jobs.len());
            for jobs in jobs.chunks(BATCH) {
                let there: Vec<String> = self
                    .call(&self.scripts.push, |call| {
                        for job in jobs {
                            let when = match job.when {
                                When::Now => "+0".to_owned(),
                                When::In(wait) => format!("+{}", whole(wait)),
                                When::At(time) => millis(time).to_string(),
                            };
                            call.arg(job.id.to_string()).arg(&*job.name).arg(&*job.queue);
                            call.arg(&job.payload).arg(job.priority).arg(job.tries);
                            call.arg(job.timeout.map_or(0, whole));
                            call.arg(job.unique.as_deref().unwrap_or_default()).arg(when);
                        }
                    })
                    .await?;
                for (job, there) in jobs.iter().zip(there) {
                    let id: Id = there.parse()?;
                    pushed.push(Pushed { id, duplicate: id != job.id });
                }
            }
            Ok(pushed)
        })
    }

    fn take<'a>(&'a self, wanted: Wanted<'a>) -> Pending<'a, Batch> {
        type Found = (String, u32, u32, String, String, u32, u64);
        Box::pin(async move {
            let (next, found): (i64, Vec<Found>) = self
                .call(&self.scripts.take, |call| {
                    call.arg(wanted.limit.min(BATCH))
                        .arg(whole(wanted.lease))
                        .arg(whole(self.keep_failed));
                    call.arg(LOST).arg(wanted.queues.len()).arg(wanted.queues).arg(wanted.names);
                })
                .await?;
            let taken = |(id, turn, attempt, name, payload, tries, timeout): Found| {
                Ok(Taken {
                    claim: Claim { id: id.parse()?, turn },
                    name: name.into(),
                    payload,
                    attempt,
                    tries,
                    timeout: (timeout > 0).then(|| Duration::from_millis(timeout)),
                })
            };
            let jobs = found.into_iter().map(taken).collect::<Result<_>>()?;
            Ok(Batch { jobs, next: u64::try_from(next).ok().map(Duration::from_millis) })
        })
    }

    fn settle<'a>(&'a self, ended: &'a [Settled]) -> Pending<'a> {
        Box::pin(async move {
            self.call(&self.scripts.settle, |call| {
                for Settled { claim, outcome } in ended {
                    let (what, wait, error) = match outcome {
                        Outcome::Done => ("done", 0, ""),
                        Outcome::Retry { wait, error } => ("retry", whole(*wait), error.as_str()),
                        Outcome::Failed { error } => ("failed", 0, error.as_str()),
                        Outcome::Returned => ("returned", 0, ""),
                    };
                    call.arg(claim.id.to_string()).arg(claim.turn).arg(what).arg(wait).arg(error);
                }
            })
            .await
        })
    }

    fn extend<'a>(&'a self, claims: &'a [Claim], lease: Duration) -> Pending<'a, Vec<Claim>> {
        Box::pin(async move {
            let lost: Vec<usize> = self
                .call(&self.scripts.extend, |call| {
                    call.arg(whole(lease));
                    for claim in claims {
                        call.arg(claim.id.to_string()).arg(claim.turn);
                    }
                })
                .await?;
            Ok(lost.into_iter().filter_map(|place| claims.get(place).copied()).collect())
        })
    }

    fn find(&self, id: Id) -> Pending<'_, Option<Entry>> {
        Box::pin(async move { Ok(self.look("find", Some(id), 1).await?.pop()) })
    }

    fn failed(&self, before: Option<Id>, limit: usize) -> Pending<'_, Vec<Entry>> {
        Box::pin(self.look("failed", before, limit))
    }

    fn replay(&self, id: Id) -> Pending<'_, bool> {
        Box::pin(async move { Ok(self.change("replay", id).await? > 0) })
    }

    fn replay_all(&self) -> Pending<'_, u64> {
        // Only those that failed before now, or a job that fails at once would go round and round.
        Box::pin(async { self.change_all("replay_all", self.numbers().await?[0]).await })
    }

    fn forget(&self, id: Id) -> Pending<'_, bool> {
        Box::pin(async move { Ok(self.change("forget", id).await? > 0) })
    }

    fn cancel(&self, id: Id) -> Pending<'_, bool> {
        Box::pin(async move { Ok(self.change("cancel", id).await? > 0) })
    }

    fn clear(&self) -> Pending<'_, u64> {
        Box::pin(self.change_all("clear", 0))
    }

    fn counts(&self) -> Pending<'_, Counts> {
        Box::pin(async {
            let [_, ready, waiting, running, failed] =
                self.numbers().await?.map(|number| u64::try_from(number).unwrap_or(0));
            Ok(Counts { ready, waiting, running, failed })
        })
    }

    fn signal(&self) -> Signal {
        self.listener.lock().get_or_insert_with(|| {
            let channel = format!("{}wake", self.root);
            let listen = open::listen(self.client.clone(), channel, self.signal.clone());
            tokio::spawn(listen).abort_handle()
        });
        self.signal.clone()
    }

    fn poll(&self) -> Duration {
        Duration::from_secs(2)
    }
}
