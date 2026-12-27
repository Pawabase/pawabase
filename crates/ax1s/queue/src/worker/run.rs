//! The loop of a worker: wait for room, take, start; and in the end wait for what runs.

use super::{
    Worker,
    held::{Held, keep},
    settle::settle,
};
use crate::{
    Error, Result,
    store::{Outcome, Settled, Taken, Wanted},
    task::{Life, Stop},
};
use ax1s_core::Backoff;
use futures_util::FutureExt;
use std::{any::Any, future::Future, panic::AssertUnwindSafe, pin::pin, sync::Arc, time::Duration};
use tokio::{
    select,
    sync::{Semaphore, mpsc, watch},
    task::JoinSet,
    time::{sleep, timeout},
};
use tracing::Instrument;

/// How many jobs are taken in one call at most.
const BATCH: usize = 500;
/// The longest error that is kept, in bytes.
const LONGEST_ERROR: usize = 2000;
/// How long the last ends may take to be written when the worker stops.
const LAST_WORDS: Duration = Duration::from_secs(10);

/// Works until `stop` ends. `stop` goes on all the while, also when the worker waits for the store:
/// it may be using the same store, and hold what the worker waits for.
pub async fn run(worker: Worker, stop: impl Future) -> Result {
    let told = watch::Sender::new(false);
    let mut heard = told.subscribe();
    let mut work = pin!(work(worker, async move { heard.wait_for(|told| *told).await.is_ok() }));
    select! {
        ended = &mut work => return ended,
        _ = stop => {}
    }
    told.send_replace(true);
    work.await
}

async fn work(mut worker: Worker, stop: impl Future) -> Result {
    let mut stop = pin!(stop);
    let shared = Arc::new(std::mem::take(&mut worker.shared));
    let worker = Arc::new(worker);
    let store = worker.queue.store.clone();
    let names: Vec<String> = worker.handlers.keys().map(ToString::to_string).collect();
    let queues = match &worker.queues {
        Some(queues) => queues.clone(),
        None => worker.home.iter().map(ToString::to_string).collect(),
    };
    let poll = worker.poll.unwrap_or_else(|| store.poll());

    // Both sets stop their tasks when this future is dropped.
    let (held, room) = (Arc::new(Held::default()), Arc::new(Semaphore::new(worker.concurrency)));
    let (ends, inbox) = mpsc::channel(worker.concurrency.min(1000));
    let mut helpers = JoinSet::new();
    let settler = helpers.spawn(settle(store.clone(), inbox, held.clone())).id();
    helpers.spawn(keep(store.clone(), held.clone(), worker.lease));
    let mut running = JoinSet::new();

    let mut bell = store.signal().listen();
    let troubles = Backoff::new("100ms", "10s");
    let mut failures = 0;
    tracing::debug!(?names, ?queues, "worker started");

    loop {
        let first = select! {
            biased;
            _ = &mut stop => break,
            room = room.clone().acquire_owned() => room?,
        };
        while running.try_join_next().is_some() {}
        if room.available_permits() < worker.concurrency.min(BATCH) / 4 {
            // Busy: a moment later there is room for more, and one trip gets them all.
            sleep(Duration::from_millis(1)).await;
        }
        let limit = (1 + room.available_permits()).min(BATCH);
        let mut permits = first;
        if let Ok(more) = room.clone().try_acquire_many_owned(limit as u32 - 1) {
            permits.merge(more);
        }
        let limit = permits.num_permits();

        // Not raced against `stop`: jobs would be taken and nobody would have them.
        let wanted = Wanted { queues: &queues, names: &names, limit, lease: worker.lease };
        let batch = match store.take(wanted).await {
            Ok(batch) => batch,
            Err(error) => {
                failures += 1;
                tracing::warn!(?error, "cannot take jobs, trying again");
                drop(permits);
                select! {
                    _ = &mut stop => break,
                    () = sleep(troubles.wait(failures)) => continue,
                }
            }
        };
        failures = 0;

        let found = batch.jobs.len();
        let lives = held.add(&batch.jobs, worker.timeout);
        for (job, life) in batch.jobs.into_iter().zip(lives) {
            let permit = permits.split(1);
            let (worker, shared, ends) = (worker.clone(), shared.clone(), ends.clone());
            running.spawn(async move {
                let claim = job.claim;
                if let Some(outcome) = attempt(&worker, job, life, shared).await {
                    // Room is made only once this is on its way, so ends cannot pile up.
                    let _ = ends.send(Settled { claim, outcome }).await;
                }
                drop(permit);
            });
        }
        drop(permits);

        if found < limit {
            let wait = batch.next.map_or(poll, |next| next.min(poll));
            select! {
                biased;
                _ = &mut stop => break,
                () = bell.heard() => {}
                () = sleep(wait.max(Duration::from_millis(1))) => {}
            }
        }
    }

    tracing::debug!(running = running.len(), "worker stopping");
    drop(ends);
    if timeout(worker.grace, all(&mut running)).await.is_err() {
        held.stop_all();
        // Only handlers that never wait for anything are still there after this.
        let _ = timeout(LAST_WORDS, all(&mut running)).await;
        running.abort_all();
    }
    let _ = timeout(LAST_WORDS, async {
        while let Some(ended) = helpers.join_next_with_id().await {
            if ended.map_or_else(|error| error.id(), |(id, ())| id) == settler {
                break;
            }
        }
    })
    .await;
    Ok(())
}

async fn all(running: &mut JoinSet<()>) {
    while running.join_next().await.is_some() {}
}

/// Runs a job once. `None` when it is no longer ours to say how it ended.
async fn attempt(
    worker: &Worker,
    job: Taken,
    life: Arc<Life>,
    shared: Arc<crate::task::Shared>,
) -> Option<Outcome> {
    let (id, attempt, tries) = (job.claim.id, job.attempt, job.tries);
    let name = job.name.clone();
    let Some(handler) = worker.handlers.get(&*name) else {
        // A store that hands out what was not asked for.
        return Some(Outcome::Returned);
    };
    let span = tracing::info_span!("job", name = &*name, %id, attempt);
    let run = AssertUnwindSafe(async { handler(job, life.clone(), shared).await }).catch_unwind();
    let result = select! {
        biased;
        result = run.instrument(span.clone()) => {
            result.unwrap_or_else(|panic| Err(Error::internal(words(&*panic))))
        }
        stop = life.over() => match stop {
            Stop::Closing => return Some(Outcome::Returned),
            Stop::Timeout => Err(Error::timeout("It took too long.")),
            Stop::Lost => {
                tracing::warn!(parent: &span, "stopped: cancelled, or another worker has it");
                return None;
            }
        },
    };
    let Err(error) = result else {
        return Some(Outcome::Done);
    };
    let text = describe(&error);
    if attempt >= tries || life.hopeless() {
        tracing::error!(parent: &span, ?error, "job failed for good");
        return Some(Outcome::Failed { error: text });
    }
    let wait = life.again().unwrap_or_else(|| worker.backoff.wait(attempt));
    tracing::warn!(parent: &span, ?error, ?wait, "job failed, trying again later");
    Some(Outcome::Retry { wait, error: text })
}

fn words(panic: &(dyn Any + Send)) -> String {
    let text = panic.downcast_ref::<&str>().copied();
    let text = text.or_else(|| panic.downcast_ref::<String>().map(String::as_str));
    text.map_or_else(|| "It panicked.".into(), |text| format!("It panicked: {text}"))
}

/// The message and its cause, without what a database cannot keep.
fn describe(error: &Error) -> String {
    let mut text = error.to_string();
    if let Some(cause) = error.source().map(ToString::to_string).filter(|cause| *cause != text) {
        text = format!("{text} ({cause})");
    }
    text.retain(|c| c != '\0');
    let end = (0..=LONGEST_ERROR.min(text.len())).rev().find(|end| text.is_char_boundary(*end));
    text.truncate(end.unwrap_or(0));
    text
}
