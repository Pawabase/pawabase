//! Working the queue off: as many jobs at once as there is room for, each in a task of its own.

use std::{
    sync::{Arc, atomic::Ordering},
    time::{Duration, Instant},
};

use super::{Handler, Job, Jobs, LONGEST, Outcome};
use crate::App;

/// How often to look when nobody wakes us: for jobs that become due, and those other servers
/// queued.
const TICK: Duration = Duration::from_millis(1000);

impl Jobs {
    /// Runs until the program ends.
    pub async fn run(app: Arc<App>) {
        loop {
            let running = app.jobs.running.load(Ordering::Acquire);
            let free = app.jobs.at_once.saturating_sub(running);
            let taken = if free == 0 {
                0
            } else {
                match Self::start(&app, free as i64).await {
                    Ok(taken) => taken,
                    Err(error) => {
                        tracing::error!(
                            error = %format!("{error:#}"),
                            "the queue could not be read; trying again"
                        );
                        tokio::time::sleep(Duration::from_secs(2)).await;
                        0
                    }
                }
            };
            // All places are taken and there may be more: the first job to end wakes us.
            if taken > 0 && taken == free {
                app.jobs.wake.notified().await;
                continue;
            }
            let _ = tokio::time::timeout(TICK, app.jobs.wake.notified()).await;
        }
    }

    /// Takes jobs and starts them. Gives back how many were taken.
    async fn start(app: &Arc<App>, most: i64) -> anyhow::Result<usize> {
        let jobs = Self::take(app, most).await?;
        let taken = jobs.len();
        for job in jobs {
            let handler = app
                .jobs
                .handlers
                .read()
                .unwrap()
                .get(job.kind.as_str())
                .cloned();
            let Some(handler) = handler else {
                continue;
            };
            app.jobs.running.fetch_add(1, Ordering::AcqRel);
            tokio::spawn(work(app.clone(), handler, job));
        }
        Ok(taken)
    }
}

/// Does one job and writes down how it ended.
async fn work(app: Arc<App>, handler: Arc<dyn Handler>, job: Job) {
    let started = Instant::now();
    let outcome = attempt(&app, handler, &job).await;
    // When the database is away for a moment, what was done should not be done again for that.
    for wait in [0u64, 1, 5] {
        tokio::time::sleep(Duration::from_secs(wait)).await;
        match Jobs::finish(&app, &job, &outcome, started.elapsed()).await {
            Ok(()) => break,
            Err(error) => tracing::error!(
                job = job.id,
                error = %format!("{error:#}"),
                "a job's end could not be written down"
            ),
        }
    }
    app.jobs.running.fetch_sub(1, Ordering::AcqRel);
    app.jobs.wake();
}

/// Lets the handler do it, in a task of its own: a panic in it ends that task and not this one.
async fn attempt(app: &Arc<App>, handler: Arc<dyn Handler>, job: &Job) -> Outcome {
    let task = {
        let (app, job) = (app.clone(), job.clone());
        tokio::spawn(async move { handler.run(&app, &job).await })
    };
    let stop = task.abort_handle();
    match tokio::time::timeout(LONGEST, task).await {
        Ok(Ok(outcome)) => outcome,
        Ok(Err(error)) => Outcome::failed(format!("It crashed: {error}")),
        Err(_) => {
            stop.abort();
            Outcome::failed("It took too long.")
        }
    }
}
