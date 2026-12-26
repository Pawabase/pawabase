//! Functions that run on their own: put in the kernel's queue here, and run by [`RunFunction`]
//! when their turn comes.

mod run;
mod stops;

use chrono::{TimeDelta, Utc};
use kernel::jobs::{Jobs, NewJob};
use kernel::{App, Error, Result};
use serde_json::{Value, json};

use crate::history::clean;

pub use run::RunFunction;
pub use stops::{cancel, hear_stops};

/// The longest a run can be put off, in seconds.
const LONGEST_DELAY: f64 = 30.0 * 24.0 * 3600.0;

/// The most a run can be tried again.
const MOST_RETRIES: i32 = 20;

/// The largest payload.
const LARGEST: usize = 2 << 20;

/// What the kernel's queue calls a run of a function.
pub const RUN_JOB: &str = "function";

/// How a run is to be queued.
pub struct Ask {
    pub delay: f64,
    pub retries: Option<i32>,
    pub key: Option<String>,
    pub started_by: &'static str,
    pub depth: i32,
}
/// Puts a run in the queue. With a key that is there already, gives back the run that has it.
pub async fn put(app: &App, function: &str, payload: Value, ask: Ask) -> Result<Value> {
    if !(0.0..=LONGEST_DELAY).contains(&ask.delay) {
        return Err(
            Error::invalid("A run can be put off for up to 30 days, in seconds.")
                .code("invalid_delay"),
        );
    }
    if ask
        .key
        .as_ref()
        .is_some_and(|key| key.is_empty() || key.len() > 200)
    {
        return Err(Error::invalid("A key has 1 to 200 characters."));
    }
    if payload.to_string().len() > LARGEST {
        return Err(
            Error::invalid("That is too much to put in the queue: at most 1 MB.").code("too_large"),
        );
    }
    let job = NewJob {
        started_by: ask.started_by.into(),
        depth: ask.depth,
        unique_key: ask.key,
        due_at: (ask.delay > 0.0)
            .then(|| Utc::now() + TimeDelta::milliseconds((ask.delay * 1000.0) as i64)),
        max_attempts: ask.retries.unwrap_or(4).clamp(0, MOST_RETRIES) + 1,
        ..NewJob::new(RUN_JOB, function, clean(payload))
    };
    let client = app.db().await?;
    if let Some(id) = Jobs::enqueue(&client, &job).await? {
        app.jobs.wake();
        return Ok(json!({"id": id}));
    }
    let id: Option<String> = client
        .query_opt(
            "SELECT id FROM pb.jobs WHERE kind = $1 AND target = $2 AND unique_key = $3",
            &[&RUN_JOB, &function, &job.unique_key],
        )
        .await?
        .map(|row| row.get(0));
    Ok(json!({"id": id, "already": true}))
}

/// Runs something in the history again, as it was. `once`: not when it was run again this way already.
pub async fn again(
    client: &impl deadpool_postgres::GenericClient,
    kind: &'static str,
    id: &str,
    once: bool,
) -> Result<Option<String>> {
    let row = client
        .query_opt(
            "SELECT target, payload, event_id, max_attempts, state IN \
             ('waiting', 'running'), started_by FROM pb.jobs WHERE id = $1 AND kind = $2",
            &[&id, &kind],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is nothing like that in the history."))?;
    if row.get(4) {
        return Err(Error::conflict("It is still waiting or running.").code("not_finished"));
    }
    let job = NewJob {
        started_by: row.get(5),
        event_id: row.get(2),
        max_attempts: row.get(3),
        unique_key: once.then(|| format!("replay:{id}")),
        ..NewJob::new(kind, row.get::<_, String>(0), row.get(1))
    };
    let made = Jobs::enqueue(client, &job).await?;
    client
        .execute(
            "UPDATE pb.jobs SET again_of = $2, by_hand = true WHERE id = $1",
            &[&made, &id],
        )
        .await?;
    Ok(made)
}
