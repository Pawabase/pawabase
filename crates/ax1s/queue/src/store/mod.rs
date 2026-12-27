//! What a place to keep jobs has to do. Write your own by implementing [`Store`].

mod types;

pub use types::*;

use crate::Signal;
use ax1s_core::{Id, Result};
use std::{future::Future, pin::Pin, time::Duration};

/// What the calls of a [`Store`] return. Write `Box::pin(async move { ... })`.
pub type Pending<'a, T = ()> = Pin<Box<dyn Future<Output = Result<T>> + Send + 'a>>;

/// A place to keep jobs.
///
/// The rules that make a queue safe:
/// - A job is taken by one worker at a time. Taking it adds one to its `turn` and its `attempt`,
///   and leases it for a while. When the lease runs out, it is ready again, or has failed when it
///   had its last attempt.
/// - [`settle`](Store::settle) and [`extend`](Store::extend) change a job only while it is running
///   in the same turn. Everything else is too late, and is left alone without an error.
/// - Times come from one clock for all servers, not from the server that asks.
pub trait Store: Send + Sync + 'static {
    /// Keeps these jobs, all or none, and rings the bell. A job whose unique key is in use is not
    /// kept: its answer names the one that is there. Answers are in the order of the jobs.
    fn push(&self, jobs: Vec<NewJob>) -> Pending<'_, Vec<Pushed>>;

    /// The same inside a transaction of the caller. Only databases can.
    #[cfg(feature = "db")]
    fn push_within<'a>(
        &'a self,
        _tx: &'a ax1s_db::Tx,
        _jobs: Vec<NewJob>,
    ) -> Pending<'a, Vec<Pushed>> {
        Box::pin(async {
            Err(ax1s_core::Error::invalid(
                "Only a queue in a database can push within a transaction.",
            ))
        })
    }

    /// Leases ready jobs to a worker: the highest priority first, then the oldest.
    fn take<'a>(&'a self, wanted: Wanted<'a>) -> Pending<'a, Batch>;

    /// Writes down how these jobs ended.
    fn settle<'a>(&'a self, ended: &'a [Settled]) -> Pending<'a>;

    /// Leases these jobs for longer, counted from now. Returns those that are no longer held.
    fn extend<'a>(&'a self, claims: &'a [Claim], lease: Duration) -> Pending<'a, Vec<Claim>>;

    /// Looks at one job.
    fn find(&self, id: Id) -> Pending<'_, Option<Entry>>;

    /// Failed jobs with ids below `before`, the newest first.
    fn failed(&self, before: Option<Id>, limit: usize) -> Pending<'_, Vec<Entry>>;

    /// Makes a failed job ready again, with all its attempts. False when there is none.
    fn replay(&self, id: Id) -> Pending<'_, bool>;

    /// Makes all failed jobs ready again, and says how many.
    fn replay_all(&self) -> Pending<'_, u64>;

    /// Removes a failed job. False when there is none.
    fn forget(&self, id: Id) -> Pending<'_, bool>;

    /// Removes a job that has not ended. False when there is none.
    fn cancel(&self, id: Id) -> Pending<'_, bool>;

    /// Removes everything, and says how many jobs that were.
    fn clear(&self) -> Pending<'_, u64>;

    /// How many jobs there are.
    fn counts(&self) -> Pending<'_, Counts>;

    /// The bell that rings when jobs were pushed. Without one, workers only look now and then.
    fn signal(&self) -> Signal {
        Signal::new()
    }

    /// How often an idle worker looks without being woken.
    fn poll(&self) -> Duration {
        Duration::from_secs(1)
    }
}
