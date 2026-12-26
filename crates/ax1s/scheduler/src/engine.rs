//! The loop that sleeps until the next time, and the runs it starts.

use crate::{
    Claims, DateTime, Run,
    claims::{Claimed, Terms},
    job::{Job, delta},
};
use ax1s_core::{Error, Result};
use chrono::Utc;
use chrono_tz::Tz;
use std::{
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::{runtime, sync::Notify};
use tokio_util::{sync::CancellationToken, task::TaskTracker};

/// The clock is looked at this often at least, in case someone set it or the computer slept.
const LONGEST_SLEEP: Duration = Duration::from_secs(30);

/// A run that is later than this was missed, and is left out.
const LATE: Duration = Duration::from_secs(60);

pub(crate) struct Shared {
    pub(crate) jobs: Vec<Job>,
    pub(crate) grace: Option<Duration>,
    pub(crate) runtime: runtime::Handle,
    pub(crate) tasks: TaskTracker,
    /// Wakes the loop when a next time was changed.
    pub(crate) wake: Notify,
    /// No new runs.
    pub(crate) stop: CancellationToken,
    /// Also ends the runs that are going.
    pub(crate) cut: CancellationToken,
    zone: Tz,
    claims: Option<Arc<dyn Claims>>,
    lease: Duration,
}

impl Shared {
    pub(crate) fn new(
        zone: Tz,
        jobs: Vec<Job>,
        claims: Option<Arc<dyn Claims>>,
        lease: Duration,
        grace: Option<Duration>,
        runtime: runtime::Handle,
    ) -> Arc<Self> {
        Arc::new(Self {
            jobs,
            grace,
            runtime,
            tasks: TaskTracker::new(),
            wake: Notify::new(),
            stop: CancellationToken::new(),
            cut: CancellationToken::new(),
            zone,
            claims,
            lease,
        })
    }

    pub(crate) fn now(&self) -> DateTime {
        Utc::now().with_timezone(&self.zone)
    }
}

pub(crate) async fn run(shared: Arc<Shared>) {
    let mut before = (Instant::now(), shared.now());
    loop {
        let (instant, now) = (Instant::now(), shared.now());
        let expected = before.1 + delta(instant - before.0);
        // Set back by a second or two, the next times just come a little later. Set back by more,
        // they could be years away.
        if expected - now > delta(LATE) {
            tracing::warn!("the clock was set back, so the next times are planned again");
            for job in &shared.jobs {
                let mut slot = job.slot.lock();
                if slot.next.is_some() {
                    job.plan(&mut slot, now);
                }
            }
        }
        before = (instant, now);
        let next = (0..shared.jobs.len())
            .filter_map(|index| tick(&shared, index, now))
            .min();
        let wait = next
            .and_then(|due| (due - now).to_std().ok())
            .unwrap_or(LONGEST_SLEEP);
        tokio::select! {
            () = shared.stop.cancelled() => return,
            () = shared.wake.notified() => {}
            () = tokio::time::sleep(wait.min(LONGEST_SLEEP)) => {}
        }
    }
}

/// Starts a job if it is time, and gives the time to look at it again.
fn tick(shared: &Arc<Shared>, index: usize, now: DateTime) -> Option<DateTime> {
    let job = &shared.jobs[index];
    let mut slot = job.slot.lock();
    let (planned, due) = slot.next?;
    if due > now {
        return Some(due);
    }
    job.plan(&mut slot, now.max(planned));
    if now - due > delta(LATE) {
        tracing::warn!(job = job.name, %planned, "this run was missed and is left out");
    } else if slot.running {
        tracing::warn!(job = job.name, %planned, "the last run is still going, so this one is left out");
    } else {
        slot.running = true;
        start(shared, index, planned, false);
    }
    slot.next.map(|(_, due)| due)
}

/// Starts a job outside its times. `false` when it runs already or everything stops.
pub(crate) fn trigger(shared: &Arc<Shared>, index: usize) -> bool {
    let mut slot = shared.jobs[index].slot.lock();
    if slot.running || shared.stop.is_cancelled() {
        return false;
    }
    slot.running = true;
    start(shared, index, shared.now(), true);
    true
}

fn start(shared: &Arc<Shared>, index: usize, planned: DateTime, triggered: bool) {
    let work = {
        let shared = shared.clone();
        async move { perform(&shared, &shared.jobs[index], planned, triggered).await }
    };
    shared.tasks.spawn_on(work, &shared.runtime);
}

async fn perform(shared: &Shared, job: &Job, planned: DateTime, triggered: bool) {
    let claimed = match &shared.claims {
        Some(claims) if job.schedule.is_shared() => {
            let time = (!triggered).then(|| planned.timestamp_millis());
            let terms = Terms {
                lease: shared.lease,
                jitter: job.jitter,
            };
            match Claimed::take(claims.clone(), &job.name, time, terms).await {
                Some(claimed) => Some(claimed),
                None => {
                    job.slot.lock().running = false;
                    return;
                }
            }
        }
        _ => None,
    };
    let (started, clock) = (shared.now(), Instant::now());
    let run = Run {
        name: job.name.clone(),
        planned,
        triggered,
    };
    let result = tokio::select! {
        result = job.work(run) => result,
        () = shared.cut.cancelled() => {
            Err(Error::unavailable("It was cut off because the scheduler stopped."))
        }
        never = hold(claimed.as_ref()) => match never {},
    };
    let took = clock.elapsed();
    match &result {
        Ok(()) => tracing::debug!(job = job.name, ?took, "done"),
        Err(error) => tracing::error!(job = job.name, ?took, ?error, "failed"),
    }
    // Let go first: whoever sees that the job is not running can then start it.
    if let Some(claimed) = claimed {
        claimed.release().await;
    }
    job.ended(started, took, &result);
}

async fn hold(claimed: Option<&Claimed>) -> std::convert::Infallible {
    match claimed {
        Some(claimed) => claimed.hold().await,
        None => std::future::pending().await,
    }
}

/// Ctrl-C and SIGTERM.
pub(crate) struct Signals {
    #[cfg(unix)]
    interrupt: tokio::signal::unix::Signal,
    #[cfg(unix)]
    terminate: tokio::signal::unix::Signal,
}

impl Signals {
    #[cfg(unix)]
    pub(crate) fn new() -> Result<Self> {
        use tokio::signal::unix::{SignalKind, signal};
        Ok(Self {
            interrupt: signal(SignalKind::interrupt())?,
            terminate: signal(SignalKind::terminate())?,
        })
    }

    #[cfg(unix)]
    pub(crate) async fn wait(&mut self) {
        tokio::select! {
            _ = self.interrupt.recv() => {}
            _ = self.terminate.recv() => {}
        }
    }

    #[cfg(not(unix))]
    pub(crate) fn new() -> Result<Self> {
        Ok(Self {})
    }

    #[cfg(not(unix))]
    pub(crate) async fn wait(&mut self) {
        if tokio::signal::ctrl_c().await.is_err() {
            std::future::pending::<()>().await;
        }
    }
}
