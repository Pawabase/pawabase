//! Looking at a running scheduler, and steering it.

use crate::{
    DateTime, JobState,
    engine::{self, Shared},
    job::Job,
};
use std::sync::Arc;

/// A running scheduler, from [`Scheduler::start`](crate::Scheduler::start).
///
/// Clone it to use it in several places. It goes on when every handle is dropped; only
/// [`stop`](Self::stop) ends it.
#[derive(Clone)]
pub struct Handle(Arc<Shared>);

impl Handle {
    pub(crate) fn start(shared: Arc<Shared>) -> Self {
        shared
            .tasks
            .spawn_on(engine::run(shared.clone()), &shared.runtime);
        Self(shared)
    }

    /// Runs a job now, also when it is paused. Its next time stays the same.
    ///
    /// Gives `false` when that cannot be: there is no such job, it is running already, or the
    /// scheduler was stopped. With several servers it also does not start while another server
    /// runs it; that is only logged.
    pub fn trigger(&self, name: &str) -> bool {
        let Some(index) = self.0.jobs.iter().position(|job| job.name == name) else {
            return false;
        };
        engine::trigger(&self.0, index)
    }

    /// Runs a job no more until [`resume`](Self::resume). A run that is going may finish.
    /// Gives `false` when there is no such job.
    ///
    /// This is about this server only.
    pub fn pause(&self, name: &str) -> bool {
        self.with(name, |job| {
            let mut slot = job.slot.lock();
            slot.paused = true;
            slot.next = None;
        })
    }

    /// Lets a paused job run again, from its next time on. Gives `false` when there is no such job.
    pub fn resume(&self, name: &str) -> bool {
        self.with(name, |job| {
            let mut slot = job.slot.lock();
            if std::mem::take(&mut slot.paused) {
                job.plan(&mut slot, self.0.now());
                self.0.wake.notify_one();
            }
        })
    }

    /// When a job runs next. `None` when it is paused, was to run once and did, or does not exist.
    pub fn next(&self, name: &str) -> Option<DateTime> {
        self.find(name)?.state().next
    }

    /// How every job is doing, in the order they were added.
    pub fn list(&self) -> Vec<JobState> {
        self.0.jobs.iter().map(Job::state).collect()
    }

    /// Starts nothing more, and waits until what still runs is done: as long as it takes, or as
    /// long as [`grace`](crate::Scheduler::grace) says.
    pub async fn stop(&self) {
        self.0.stop.cancel();
        self.0.tasks.close();
        if let Some(grace) = self.0.grace
            && tokio::time::timeout(grace, self.0.tasks.wait())
                .await
                .is_err()
        {
            tracing::warn!("some jobs were still running after {grace:?} and are cut off");
            self.0.cut.cancel();
        }
        self.0.tasks.wait().await;
    }

    /// Starts nothing more, and cuts off what still runs.
    pub async fn stop_now(&self) {
        self.0.cut.cancel();
        self.stop().await;
    }

    fn find(&self, name: &str) -> Option<&Job> {
        self.0.jobs.iter().find(|job| job.name == name)
    }

    fn with(&self, name: &str, act: impl FnOnce(&Job)) -> bool {
        self.find(name).map(act).is_some()
    }
}

impl std::fmt::Debug for Handle {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_tuple("Handle").field(&self.list()).finish()
    }
}
