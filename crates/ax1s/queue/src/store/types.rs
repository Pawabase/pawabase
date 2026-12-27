//! What goes into a store, and what comes out.

use ax1s_core::{Id, Result};
use serde::de::DeserializeOwned;
use std::{
    borrow::Cow,
    time::{Duration, SystemTime},
};

/// A job to keep.
#[derive(Debug, Clone)]
#[non_exhaustive]
pub struct NewJob {
    /// Its id.
    pub id: Id,
    /// Which handler runs it.
    pub name: Cow<'static, str>,
    /// Which queue it is in.
    pub queue: Cow<'static, str>,
    /// The job itself, as JSON.
    pub payload: String,
    /// Higher goes first.
    pub priority: i16,
    /// How often it is run at most.
    pub tries: u32,
    /// How long one try may take.
    pub timeout: Option<Duration>,
    /// Only one job with this key at a time.
    pub unique: Option<String>,
    /// When it may start.
    pub when: When,
}

/// When a job may start.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum When {
    /// At once.
    Now,
    /// After this long.
    In(Duration),
    /// At this time.
    At(SystemTime),
}

/// What became of a push.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Pushed {
    /// The job's id. For a duplicate, the id of the job that is there already.
    pub id: Id,
    /// A job with the same unique key was there, so this one was not kept.
    pub duplicate: bool,
}

/// What a worker has room for.
#[derive(Debug, Clone, Copy)]
pub struct Wanted<'a> {
    /// Look in these queues, emptying the first before the next.
    pub queues: &'a [String],
    /// Take only jobs with these names.
    pub names: &'a [String],
    /// At most this many.
    pub limit: usize,
    /// How long they are held.
    pub lease: Duration,
}

/// What a worker got.
#[derive(Debug, Default)]
pub struct Batch {
    /// The jobs, in the order to start them.
    pub jobs: Vec<Taken>,
    /// How long until a job that waits is due, as far as the store knows.
    pub next: Option<Duration>,
}

/// A job held by a worker.
#[derive(Debug, Clone)]
pub struct Taken {
    /// What to settle it with.
    pub claim: Claim,
    /// Which handler runs it.
    pub name: Cow<'static, str>,
    /// The job itself, as JSON.
    pub payload: String,
    /// Which try this is, from 1.
    pub attempt: u32,
    /// How many tries it has.
    pub tries: u32,
    /// How long this try may take.
    pub timeout: Option<Duration>,
}

/// Which job, and which time it was taken. The turn only ever goes up, also when a job is
/// replayed, so an old claim never fits again.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct Claim {
    /// The job.
    pub id: Id,
    /// How often it had been taken, with this time.
    pub turn: u32,
}

/// A job that ended, and how.
#[derive(Debug, Clone)]
pub struct Settled {
    /// Which one.
    pub claim: Claim,
    /// How it ended.
    pub outcome: Outcome,
}

/// How a try ended.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Outcome {
    /// It is done: remove it.
    Done,
    /// It failed: try again after this long.
    Retry {
        /// How long to wait.
        wait: Duration,
        /// What went wrong.
        error: String,
    },
    /// It failed for good: keep it to look at, and free its unique key.
    Failed {
        /// What went wrong.
        error: String,
    },
    /// The worker stopped before it was done. The try does not count.
    Returned,
}

/// Where a job is.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum State {
    /// It can be taken.
    Ready,
    /// It waits for its time.
    Waiting,
    /// A worker has it.
    Running,
    /// It failed for good.
    Failed,
}

/// A job as the store has it.
#[derive(Debug, Clone)]
pub struct Entry {
    /// Its id.
    pub id: Id,
    /// Which handler runs it.
    pub name: String,
    /// Which queue it is in.
    pub queue: String,
    /// Where it is.
    pub state: State,
    /// The job itself, as JSON.
    pub payload: String,
    /// Higher goes first.
    pub priority: i16,
    /// How often it was tried.
    pub attempt: u32,
    /// How often it is tried at most.
    pub tries: u32,
    /// What went wrong last. Empty when nothing did.
    pub error: String,
    /// When it is due (waiting), when its lease ends (running), or when it failed (failed).
    pub due: SystemTime,
}

impl Entry {
    /// The job itself.
    pub fn read<J: DeserializeOwned>(&self) -> Result<J> {
        Ok(serde_json::from_str(&self.payload)?)
    }

    /// When it was pushed.
    pub fn pushed(&self) -> SystemTime {
        SystemTime::UNIX_EPOCH + Duration::from_millis(self.id.millis())
    }
}

/// How many jobs there are.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Counts {
    /// They can be taken.
    pub ready: u64,
    /// They wait for their time.
    pub waiting: u64,
    /// Workers have them.
    pub running: u64,
    /// They failed for good.
    pub failed: u64,
}

/// What a job that ran out of tries by crashing its worker is kept with.
pub(crate) const LOST: &str = "The worker stopped while it was running.";
/// How long failed jobs are kept, unless you say so.
pub(crate) const KEEP_FAILED: Duration = Duration::from_secs(30 * 24 * 60 * 60);

/// Milliseconds since 1970.
#[cfg(any(feature = "redis", feature = "db"))]
pub(crate) fn millis(time: SystemTime) -> i64 {
    let since = time.duration_since(SystemTime::UNIX_EPOCH).unwrap_or_default();
    whole(since)
}

/// A duration in milliseconds. Ten thousand years are enough, and leave room to add.
#[cfg(any(feature = "redis", feature = "db"))]
pub(crate) fn whole(time: Duration) -> i64 {
    i64::try_from(time.as_millis()).unwrap_or(i64::MAX).min(315_360_000_000_000)
}
