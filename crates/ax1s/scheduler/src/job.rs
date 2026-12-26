//! One job: when it runs, what it does, and how it went.

use crate::{DateTime, Run, schedule::Schedule, task::Task};
use ax1s_core::{Error, Result};
use futures_util::FutureExt;
use parking_lot::Mutex;
use std::{any::Any, future::Future, panic::AssertUnwindSafe, pin::Pin, time::Duration};

type Work = Box<dyn Fn(Run) -> Pin<Box<dyn Future<Output = Result> + Send>> + Send + Sync>;

pub(crate) struct Job {
    pub(crate) name: String,
    pub(crate) schedule: Schedule,
    pub(crate) timeout: Option<Duration>,
    pub(crate) jitter: Duration,
    pub(crate) slot: Mutex<Slot>,
    work: Work,
}

/// What changes while the scheduler runs.
#[derive(Default)]
pub(crate) struct Slot {
    /// When it runs next: the time it is planned for, and that time with the jitter added.
    pub(crate) next: Option<(DateTime, DateTime)>,
    pub(crate) paused: bool,
    pub(crate) running: bool,
    last_run: Option<DateTime>,
    last_took: Option<Duration>,
    last_error: Option<String>,
    runs: u64,
    failures: u64,
}

/// How a job is doing, from [`Handle::list`](crate::Handle::list).
#[derive(Debug, Clone, PartialEq, Eq)]
#[non_exhaustive]
pub struct JobState {
    /// Its name.
    pub name: String,
    /// When it runs, in words or as a cron expression.
    pub schedule: String,
    /// The next time. `None` when it is paused, or was to run once and did.
    pub next: Option<DateTime>,
    /// Whether it is paused.
    pub paused: bool,
    /// Whether it is running now, on this server.
    pub running: bool,
    /// When the last run that ended here was started.
    pub last_run: Option<DateTime>,
    /// How long that run took.
    pub last_took: Option<Duration>,
    /// What went wrong in that run. `None` when it went well.
    pub last_error: Option<String>,
    /// How many runs ended on this server, well or not.
    pub runs: u64,
    /// How many of those failed.
    pub failures: u64,
}

impl Job {
    pub(crate) fn new<Args>(name: String, schedule: Schedule, task: impl Task<Args>) -> Self {
        Self {
            name,
            schedule,
            timeout: None,
            jitter: Duration::ZERO,
            slot: Mutex::default(),
            work: Box::new(move |run| task.start(run)),
        }
    }

    /// Plans the first time after this one.
    pub(crate) fn plan(&self, slot: &mut Slot, after: DateTime) {
        slot.next = self.schedule.next(after).map(|planned| {
            let wait = self.jitter.mul_f64(fastrand::f64());
            (
                planned,
                planned.checked_add_signed(delta(wait)).unwrap_or(planned),
            )
        });
    }

    /// Does the work. A panic and a run that takes too long are errors like any other.
    pub(crate) async fn work(&self, run: Run) -> Result {
        let work = AssertUnwindSafe(async { (self.work)(run).await }).catch_unwind();
        let done = match self.timeout {
            None => work.await,
            Some(most) => tokio::time::timeout(most, work).await.map_err(|_| {
                Error::timeout(format!("It took longer than {most:?} and was stopped."))
            })?,
        };
        done.unwrap_or_else(|panic| {
            Err(Error::internal(format!(
                "It panicked: {}",
                panic_message(&*panic)
            )))
        })
    }

    /// Writes down how a run went.
    pub(crate) fn ended(&self, started: DateTime, took: Duration, result: &Result) {
        let mut slot = self.slot.lock();
        slot.running = false;
        slot.runs += 1;
        slot.failures += u64::from(result.is_err());
        slot.last_run = Some(started);
        slot.last_took = Some(took);
        slot.last_error = result
            .as_ref()
            .err()
            .map(|error| error.message().to_owned());
    }

    pub(crate) fn state(&self) -> JobState {
        let slot = self.slot.lock();
        JobState {
            name: self.name.clone(),
            schedule: self.schedule.to_string(),
            next: slot.next.map(|(planned, _)| planned),
            paused: slot.paused,
            running: slot.running,
            last_run: slot.last_run,
            last_took: slot.last_took,
            last_error: slot.last_error.clone(),
            runs: slot.runs,
            failures: slot.failures,
        }
    }
}

pub(crate) fn delta(duration: Duration) -> chrono::TimeDelta {
    chrono::TimeDelta::from_std(duration).unwrap_or(chrono::TimeDelta::MAX)
}

fn panic_message(panic: &(dyn Any + Send)) -> &str {
    let text = panic.downcast_ref::<&str>().copied();
    text.or_else(|| panic.downcast_ref::<String>().map(String::as_str))
        .unwrap_or("no message")
}
