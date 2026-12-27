//! The jobs in memory, and the lists that find them.

use crate::store::{
    Batch, Claim, Counts, Entry, LOST, NewJob, Outcome, Pushed, Settled, State, Taken, Wanted, When,
};
use ax1s_core::{Error, Id, Result};
use std::{
    borrow::Cow,
    cmp::Reverse,
    collections::{BTreeSet, HashMap},
    time::{Duration, SystemTime},
};
use tokio::time::Instant;

/// How many failed jobs are kept.
const MOST_FAILED: usize = 10_000;

type Name = Cow<'static, str>;
/// Ready jobs of one name: the highest priority first, then the oldest.
type Line = BTreeSet<(Reverse<i16>, Id)>;

#[derive(Debug)]
struct Item {
    job: NewJob,
    state: State,
    attempt: u32,
    turn: u32,
    error: String,
    due: Instant,
}

/// Every job is in `all`, and in exactly one of the lists.
#[derive(Debug)]
pub struct Jobs {
    pub limit: usize,
    pub keep_failed: Duration,
    all: HashMap<Id, Item>,
    ready: HashMap<Name, HashMap<Name, Line>>,
    waiting: BTreeSet<(Instant, Id)>,
    running: BTreeSet<(Instant, Id)>,
    failed: BTreeSet<Id>,
    failed_at: BTreeSet<(Instant, Id)>,
    unique: HashMap<String, Id>,
}

impl Jobs {
    pub fn new(limit: usize, keep_failed: Duration) -> Self {
        Self {
            limit,
            keep_failed,
            all: HashMap::new(),
            ready: HashMap::new(),
            waiting: BTreeSet::new(),
            running: BTreeSet::new(),
            failed: BTreeSet::new(),
            failed_at: BTreeSet::new(),
            unique: HashMap::new(),
        }
    }

    pub fn push(&mut self, jobs: Vec<NewJob>) -> Result<Vec<Pushed>> {
        if self.all.len() + jobs.len() > self.limit {
            return Err(Error::unavailable("The queue is full.").code("queue_full"));
        }
        let now = Instant::now();
        let keep = |job: NewJob| {
            let id = job.id;
            if let Some(key) = &job.unique {
                if let Some(there) = self.unique.get(key) {
                    return Pushed { id: *there, duplicate: true };
                }
                self.unique.insert(key.clone(), id);
            }
            let wait = match job.when {
                When::Now => Duration::ZERO,
                When::In(wait) => wait,
                When::At(time) => time.duration_since(SystemTime::now()).unwrap_or_default(),
            };
            let (state, error) = (State::Failed, String::new());
            self.all.insert(id, Item { job, state, attempt: 0, turn: 0, error, due: now });
            self.start(id, now, wait);
            Pushed { id, duplicate: false }
        };
        Ok(jobs.into_iter().map(keep).collect())
    }

    /// Puts a job that is in no list where it can be taken, now or later.
    fn start(&mut self, id: Id, now: Instant, wait: Duration) {
        let Some(item) = self.all.get_mut(&id) else {
            return;
        };
        if wait.is_zero() {
            (item.state, item.due) = (State::Ready, now);
            let lines = self.ready.entry(item.job.queue.clone()).or_default();
            lines
                .entry(item.job.name.clone())
                .or_default()
                .insert((Reverse(item.job.priority), id));
        } else {
            (item.state, item.due) = (State::Waiting, crate::task::after(wait));
            self.waiting.insert((item.due, id));
        }
    }

    /// Puts a job that is in no list among the failed.
    fn fail(&mut self, id: Id, now: Instant, error: String) {
        let Some(item) = self.all.get_mut(&id) else {
            return;
        };
        (item.state, item.due, item.error) = (State::Failed, now, error);
        if let Some(key) = item.job.unique.take() {
            self.unique.remove(&key);
        }
        self.failed.insert(id);
        self.failed_at.insert((now, id));
    }

    /// Takes a job out of the list it is in.
    fn unlist(&mut self, id: Id) {
        let Some(item) = self.all.get(&id) else {
            return;
        };
        match item.state {
            State::Waiting => _ = self.waiting.remove(&(item.due, id)),
            State::Running => _ = self.running.remove(&(item.due, id)),
            State::Failed => {
                self.failed.remove(&id);
                self.failed_at.remove(&(item.due, id));
            }
            State::Ready => {
                let Some(lines) = self.ready.get_mut(&item.job.queue) else {
                    return;
                };
                if let Some(line) = lines.get_mut(&item.job.name) {
                    line.remove(&(Reverse(item.job.priority), id));
                    if line.is_empty() {
                        lines.remove(&item.job.name);
                    }
                }
                if lines.is_empty() {
                    self.ready.remove(&item.job.queue);
                }
            }
        }
    }

    fn delete(&mut self, id: Id) {
        self.unlist(id);
        if let Some(key) = self.all.remove(&id).and_then(|item| item.job.unique) {
            self.unique.remove(&key);
        }
    }

    /// Moves what is due, takes back what workers lost, and removes old failures.
    fn sweep(&mut self, now: Instant) {
        while let Some((_, id)) = self.waiting.first().copied().filter(|(due, _)| *due <= now) {
            self.waiting.pop_first();
            self.start(id, now, Duration::ZERO);
        }
        while let Some((_, id)) = self.running.first().copied().filter(|(due, _)| *due <= now) {
            self.running.pop_first();
            match self.all.get(&id) {
                Some(item) if item.attempt >= item.job.tries => self.fail(id, now, LOST.into()),
                _ => self.start(id, now, Duration::ZERO),
            }
        }
        while let Some((failed, id)) = self.failed_at.first().copied()
            && (self.failed_at.len() > MOST_FAILED || now - failed > self.keep_failed)
        {
            self.delete(id);
        }
    }

    pub fn take(&mut self, wanted: &Wanted<'_>) -> Batch {
        let now = Instant::now();
        self.sweep(now);
        let mut batch = Batch::default();
        for queue in wanted.queues {
            while batch.jobs.len() < wanted.limit {
                let Some(id) = self.first(queue, wanted.names) else {
                    break;
                };
                self.unlist(id);
                let Some(item) = self.all.get_mut(&id) else {
                    break;
                };
                item.turn += 1;
                item.attempt += 1;
                (item.state, item.due) = (State::Running, crate::task::after(wanted.lease));
                self.running.insert((item.due, id));
                batch.jobs.push(Taken {
                    claim: Claim { id, turn: item.turn },
                    name: item.job.name.clone(),
                    payload: item.job.payload.clone(),
                    attempt: item.attempt,
                    tries: item.job.tries,
                    timeout: item.job.timeout,
                });
            }
        }
        let next = [self.waiting.first(), self.running.first()].into_iter().flatten().min();
        batch.next = next.map(|(due, _)| due.saturating_duration_since(now));
        batch
    }

    fn first(&self, queue: &str, names: &[String]) -> Option<Id> {
        let lines = self.ready.get(queue)?;
        let firsts = names.iter().filter_map(|name| lines.get(name.as_str())?.first());
        firsts.min().map(|(_, id)| *id)
    }

    fn held(&self, claim: &Claim) -> bool {
        let item = self.all.get(&claim.id);
        item.is_some_and(|item| item.state == State::Running && item.turn == claim.turn)
    }

    /// Whether the job is to run again.
    pub fn settle(&mut self, settled: &Settled) -> bool {
        let id = settled.claim.id;
        if !self.held(&settled.claim) {
            return false;
        }
        if settled.outcome == Outcome::Done {
            self.delete(id);
            return false;
        }
        self.unlist(id);
        let now = Instant::now();
        let wait = match &settled.outcome {
            Outcome::Failed { error } => {
                self.fail(id, now, error.clone());
                return false;
            }
            Outcome::Retry { wait, error } => {
                if let Some(item) = self.all.get_mut(&id) {
                    item.error.clone_from(error);
                }
                *wait
            }
            Outcome::Returned | Outcome::Done => {
                if let Some(item) = self.all.get_mut(&id) {
                    item.attempt -= 1;
                }
                Duration::ZERO
            }
        };
        self.start(id, now, wait);
        true
    }

    pub fn extend(&mut self, claim: &Claim, lease: Duration) -> bool {
        if !self.held(claim) {
            return false;
        }
        self.unlist(claim.id);
        if let Some(item) = self.all.get_mut(&claim.id) {
            item.due = crate::task::after(lease);
            self.running.insert((item.due, claim.id));
        }
        true
    }

    pub fn find(&self, id: Id) -> Option<Entry> {
        let item = self.all.get(&id)?;
        let (now, clock) = (Instant::now(), SystemTime::now());
        let due = clock + item.due.saturating_duration_since(now);
        Some(Entry {
            id,
            name: item.job.name.to_string(),
            queue: item.job.queue.to_string(),
            state: item.state,
            payload: item.job.payload.clone(),
            priority: item.job.priority,
            attempt: item.attempt,
            tries: item.job.tries,
            error: item.error.clone(),
            due: due - now.saturating_duration_since(item.due),
        })
    }

    pub fn failed(&self, before: Option<Id>, limit: usize) -> Vec<Entry> {
        let end = before.unwrap_or(Id::from_u128(u128::MAX));
        self.failed.range(..end).rev().take(limit).filter_map(|id| self.find(*id)).collect()
    }

    pub fn replay(&mut self, id: Id) -> bool {
        if !self.failed.contains(&id) {
            return false;
        }
        self.unlist(id);
        if let Some(item) = self.all.get_mut(&id) {
            item.attempt = 0;
        }
        self.start(id, Instant::now(), Duration::ZERO);
        true
    }

    pub fn replay_all(&mut self) -> u64 {
        let failed: Vec<Id> = self.failed.iter().copied().collect();
        failed.iter().filter(|id| self.replay(**id)).count() as u64
    }

    /// Removes a job that has failed, or one that has not.
    pub fn remove(&mut self, id: Id, failed: bool) -> bool {
        let found = self.all.get(&id).is_some_and(|item| (item.state == State::Failed) == failed);
        if found {
            self.delete(id);
        }
        found
    }

    pub fn clear(&mut self) -> u64 {
        let jobs = self.all.len() as u64;
        *self = Self::new(self.limit, self.keep_failed);
        jobs
    }

    pub fn counts(&self) -> Counts {
        let (waiting, running) = (self.waiting.len() as u64, self.running.len() as u64);
        let failed = self.failed.len() as u64;
        Counts {
            ready: self.all.len() as u64 - waiting - running - failed,
            waiting,
            running,
            failed,
        }
    }
}
