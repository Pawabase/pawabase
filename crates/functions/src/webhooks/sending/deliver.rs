//! A delivery's turn in the queue: one try, written down, and what comes after it.

use std::sync::Arc;
use std::time::Duration;

use chrono::{DateTime, TimeDelta, Utc};
use kernel::jobs::{Handler, Job, Outcome};
use kernel::{App, Result};
use serde_json::json;

use crate::state::{LISTENING, of};
use crate::webhooks::sending::attempt::Tried;
use crate::webhooks::sending::{Send, WAITS};

/// An address nobody answered at for this long, over at least so many tries, is turned off.
const DEAD: TimeDelta = TimeDelta::days(3);

/// Fewer failures than this never turn an address off.
const DEAD_TRIES: i32 = 10;

#[async_trait::async_trait]
impl Handler for Send {
    async fn run(&self, app: &Arc<App>, job: &Job) -> Outcome {
        match deliver(self, app, job).await {
            Ok(outcome) => outcome,
            Err(error) => Outcome::failed(error.message),
        }
    }
}

/// Tries once, and says when to try again.
async fn deliver(send: &Send, app: &Arc<App>, job: &Job) -> Result<Outcome> {
    let over = |error: &str| {
        Ok(Outcome {
            give_up: true,
            ..Outcome::failed(error)
        })
    };
    let endpoint = app
        .db()
        .await?
        .query_opt(
            "SELECT url, sealed, old_sealed, old_until, enabled, headers \
             FROM fn.endpoints WHERE id = $1",
            &[&job.target],
        )
        .await?;
    let Some(endpoint) = endpoint else {
        return over("The webhook was deleted.");
    };
    if !endpoint.get::<_, bool>("enabled") {
        return over("The webhook is turned off.");
    }
    // a message that is sent again keeps its id: receivers use it to notice one that comes twice
    let id = job.payload["id"].as_str().unwrap_or(&job.id);
    let started = std::time::Instant::now();
    let tried = send
        .attempt(app, &endpoint, id, job.payload.to_string())
        .await;
    let ms = started.elapsed().as_millis() as i32;
    let off = write(app, job, &tried, ms).await?;
    let planned =
        Duration::from_secs(WAITS[(job.attempt.max(1) as usize - 1).min(WAITS.len() - 1)])
            .mul_f64(rand::random_range(0.9..1.1));
    Ok(Outcome {
        ok: tried.error.is_none(),
        result: Some(json!({"status": tried.status, "answer": tried.answer, "ms": ms})),
        logs: None,
        error: tried.error,
        give_up: off,
        again_in: Some(
            tried
                .wait
                .map_or(planned, |s| planned.max(Duration::from_secs(s))),
        ),
    })
}

/// Writes one try down. True when the webhook was turned off because of it.
async fn write(app: &App, job: &Job, tried: &Tried, ms: i32) -> Result<bool> {
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    tx.execute(
        "INSERT INTO fn.tries (job, status, error, answer, ms) \
             VALUES ($1, $2, $3, $4, $5)",
        &[&job.id, &tried.status, &tried.error, &tried.answer, &ms],
    )
    .await?;
    let gone = tried.status == Some(410);
    let mut off = false;
    if tried.error.is_none() {
        tx.execute(
            "UPDATE fn.endpoints SET failing_since = NULL, failures = 0 \
             WHERE id = $1 AND failures > 0",
            &[&job.target],
        )
        .await?;
    } else if let Some(row) = tx
        .query_opt(
            "UPDATE fn.endpoints SET failing_since = \
             coalesce(failing_since, now()), failures = failures + 1 WHERE id = $1 RETURNING \
             failing_since, failures",
            &[&job.target],
        )
        .await?
    {
        off = gone
            || (row.get::<_, i32>(1) >= DEAD_TRIES
                && Utc::now() - row.get::<_, DateTime<Utc>>(0) >= DEAD);
        let reason = if gone {
            "The address answered that it wants no more messages (410)."
        } else {
            "Nothing it was sent in three days arrived."
        };
        if off {
            tx.execute(
                "UPDATE fn.endpoints SET enabled = false, off_reason = $2 WHERE id = $1",
                &[&job.target, &reason],
            )
            .await?;
        }
    }
    tx.commit().await?;
    if off {
        of(app)?.changed(app, LISTENING).await?;
    }
    Ok(off)
}
