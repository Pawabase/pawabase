//! What the table and the handlers tell each other about the jobs that run here: the whole job on
//! the way in, and what came of it on the way out. The worker between them only knows ids.

use std::{
    collections::HashMap,
    sync::{Mutex, MutexGuard},
    time::Instant,
};

use ax1s_core::Id;

use super::{Job, Outcome};

struct Run {
    job: Job,
    since: Instant,
    outcome: Option<Outcome>,
}

/// Every job from when it is taken until its end is written down.
#[derive(Default)]
pub struct Held(Mutex<HashMap<Id, Run>>);

impl Held {
    fn lock(&self) -> MutexGuard<'_, HashMap<Id, Run>> {
        self.0.lock().unwrap_or_else(|error| error.into_inner())
    }

    /// It was taken, and starts now.
    pub fn add(&self, id: Id, job: Job) {
        self.lock().insert(id, Run { job, since: Instant::now(), outcome: None });
    }

    pub fn job(&self, id: Id) -> Option<Job> {
        self.lock().get(&id).map(|run| run.job.clone())
    }

    /// Keeps what a handler gave back until the table writes it down.
    pub fn ended(&self, id: Id, outcome: Outcome) {
        if let Some(run) = self.lock().get_mut(&id) {
            run.outcome = Some(outcome);
        }
    }

    /// How long it has run in milliseconds, and what its handler gave back if it came that far.
    pub fn look<T>(&self, id: Id, read: impl FnOnce(i32, Option<&Outcome>) -> T) -> T {
        let runs = self.lock();
        let run = runs.get(&id);
        let took = run.map_or(0, |run| run.since.elapsed().as_millis());
        read(i32::try_from(took).unwrap_or(i32::MAX), run.and_then(|run| run.outcome.as_ref()))
    }

    /// Lets go of a job. One that was taken again meanwhile stays.
    pub fn remove(&self, id: Id, turn: u32) {
        let mut runs = self.lock();
        if runs.get(&id).is_some_and(|run| run.job.attempt as u32 == turn) {
            runs.remove(&id);
        }
    }
}
