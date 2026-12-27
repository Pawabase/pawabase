//! Working the queue off, with a worker of `ax1s-queue`: as many jobs at once as there is room for.

use std::{future::pending, sync::Arc, time::Duration};

use ax1s_core::{Backoff, Error};
use ax1s_queue::{Queue, Task, Worker};

use super::{Handler, Jobs, LONGEST, held::Held, table::Table};
use crate::engine::App;

/// Seconds before each new try.
const WAITS: [f64; 7] = [10.0, 30.0, 120.0, 600.0, 1800.0, 7200.0, 21600.0];

impl Jobs {
    /// Runs until the program ends. Every [`Handler`] has to be there by now.
    pub async fn run(app: Arc<App>) {
        let held = Arc::new(Held::default());
        let table = Table { db: app.db.clone(), bell: app.jobs.bell.clone(), held: held.clone() };
        let handlers: Vec<_> = app
            .jobs
            .handlers
            .read()
            .unwrap()
            .iter()
            .map(|(kind, by)| (*kind, by.clone()))
            .collect();
        if handlers.is_empty() {
            return;
        }
        let mut worker = Worker::new(Queue::new(table))
            .concurrency(app.jobs.at_once)
            .timeout(LONGEST)
            .backoff(Backoff::new("10s", "6h"));
        for (kind, handler) in handlers {
            let (app, held) = (app.clone(), held.clone());
            worker = worker
                .on_name(kind, move |task| work(app.clone(), handler.clone(), held.clone(), task));
        }
        if let Err(error) = worker.run_until(pending::<()>()).await {
            tracing::error!(?error, "the queue is not worked off");
        }
    }
}

/// Does one job. What it gives back beside "done" or "failed" goes to the table through `held`.
async fn work(
    app: Arc<App>,
    handler: Arc<dyn Handler>,
    held: Arc<Held>,
    task: Task<String>,
) -> ax1s_core::Result {
    let Some(job) = held.job(task.id()) else {
        return Err(Error::internal("The job is gone."));
    };
    let mut outcome = handler.run(&app, &job).await;
    let (ok, give_up, again_in) = (outcome.ok, outcome.give_up, outcome.again_in);
    let error = outcome.error.get_or_insert_with(|| "It failed.".into()).clone();
    held.ended(task.id(), outcome);
    if ok {
        return Ok(());
    }
    let error = Error::internal(error);
    if give_up {
        return Err(task.give_up(error));
    }
    task.again_in(again_in.unwrap_or_else(|| planned(job.attempt)));
    Err(error)
}

/// How long to wait after this try. Not all the same, when many failed together.
fn planned(attempt: i32) -> Duration {
    let before = attempt.max(1) as usize - 1;
    let wait = WAITS[before.min(WAITS.len() - 1)];
    Duration::from_secs_f64(wait * rand::random_range(0.9..1.2))
}
