//! Jobs in the memory of this program.

mod jobs;

use crate::{
    Signal,
    store::{
        Batch, Claim, Counts, Entry, KEEP_FAILED, NewJob, Pending, Pushed, Settled, Store, Wanted,
    },
};
use ax1s_core::{Id, IntoDuration, Result};
use jobs::Jobs;
use parking_lot::Mutex;
use std::{future::ready, time::Duration};

/// Keeps jobs in memory: the fastest, and gone when the program ends.
///
/// ```
/// use ax1s_queue::{Memory, Queue};
/// let queue = Queue::new(Memory::new().limit(10_000).keep_failed("1d"));
/// ```
#[derive(Debug)]
pub struct Memory {
    jobs: Mutex<Jobs>,
    signal: Signal,
}

impl Memory {
    /// Room for a million jobs. Of the failed ones, the last 10,000 are kept, for 30 days.
    pub fn new() -> Self {
        Self { jobs: Mutex::new(Jobs::new(1_000_000, KEEP_FAILED)), signal: Signal::new() }
    }

    /// Refuses a push when there are this many jobs.
    pub fn limit(mut self, jobs: usize) -> Self {
        self.jobs.get_mut().limit = jobs;
        self
    }

    /// Removes failed jobs after this long.
    pub fn keep_failed(mut self, time: impl IntoDuration) -> Self {
        self.jobs.get_mut().keep_failed = time.into_duration();
        self
    }

    /// Does it at once: there is nothing to wait for.
    fn now<T: Send + 'static>(
        &self,
        change: impl FnOnce(&mut Jobs) -> Result<T>,
    ) -> Pending<'_, T> {
        let result = change(&mut self.jobs.lock());
        Box::pin(ready(result))
    }

    /// The same, and wakes the workers.
    fn wake<T: Send + 'static>(
        &self,
        change: impl FnOnce(&mut Jobs) -> Result<T>,
    ) -> Pending<'_, T> {
        let done = self.now(change);
        self.signal.ring();
        done
    }
}

impl Default for Memory {
    fn default() -> Self {
        Self::new()
    }
}

impl Store for Memory {
    fn push(&self, jobs: Vec<NewJob>) -> Pending<'_, Vec<Pushed>> {
        self.wake(|all| all.push(jobs))
    }

    fn take<'a>(&'a self, wanted: Wanted<'a>) -> Pending<'a, Batch> {
        self.now(|all| Ok(all.take(&wanted)))
    }

    fn settle<'a>(&'a self, ended: &'a [Settled]) -> Pending<'a> {
        let mut again = false;
        let done = self.now(|all| {
            ended.iter().for_each(|settled| again |= all.settle(settled));
            Ok(())
        });
        if again {
            self.signal.ring();
        }
        done
    }

    fn extend<'a>(&'a self, claims: &'a [Claim], lease: Duration) -> Pending<'a, Vec<Claim>> {
        self.now(|all| {
            Ok(claims.iter().copied().filter(|claim| !all.extend(claim, lease)).collect())
        })
    }

    fn find(&self, id: Id) -> Pending<'_, Option<Entry>> {
        self.now(|all| Ok(all.find(id)))
    }

    fn failed(&self, before: Option<Id>, limit: usize) -> Pending<'_, Vec<Entry>> {
        self.now(|all| Ok(all.failed(before, limit)))
    }

    fn replay(&self, id: Id) -> Pending<'_, bool> {
        self.wake(|all| Ok(all.replay(id)))
    }

    fn replay_all(&self) -> Pending<'_, u64> {
        self.wake(|all| Ok(all.replay_all()))
    }

    fn forget(&self, id: Id) -> Pending<'_, bool> {
        self.now(|all| Ok(all.remove(id, true)))
    }

    fn cancel(&self, id: Id) -> Pending<'_, bool> {
        self.now(|all| Ok(all.remove(id, false)))
    }

    fn clear(&self) -> Pending<'_, u64> {
        self.now(|all| Ok(all.clear()))
    }

    fn counts(&self) -> Pending<'_, Counts> {
        self.now(|all| Ok(all.counts()))
    }

    fn signal(&self) -> Signal {
        self.signal.clone()
    }

    fn poll(&self) -> Duration {
        Duration::from_secs(5)
    }
}
