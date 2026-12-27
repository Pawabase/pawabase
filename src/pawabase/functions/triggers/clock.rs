//! The clock: functions that run every so often, or at the times of a cron expression.
//!
//! When a function runs next is in the database, and taking a schedule and planning its next time
//! are one transaction: with several servers one of them has it.

use ax1s_db::{Record, sql};
use std::sync::Arc;
use std::time::Duration;

use crate::engine::jobs::{Jobs, NewJob};
use crate::engine::{App, Result};
use chrono::{DateTime, Utc};
use serde_json::{Value, json};

use crate::functions::queue::RUN_JOB;
use crate::functions::triggers::times;

/// Looks for schedules that are due, for as long as the server runs.
pub async fn run(app: Arc<App>) {
    loop {
        match tick(&app).await {
            Ok(0) => tokio::time::sleep(Duration::from_millis(1000)).await,
            Ok(_) => app.jobs.wake(),
            Err(error) => {
                tracing::error!(%error, "schedules could not be looked at; trying again");
                tokio::time::sleep(Duration::from_secs(5)).await;
            }
        }
    }
}

/// Queues what is due and plans each one's next time. Gives back how many there were.
async fn tick(app: &App) -> Result<usize> {
    let db = &app.db;
    let tx = db.begin().await?;
    let rows = tx
        .all::<Record>(sql!(
            "SELECT id, function, cron, every, timezone, data, next_at, \
             now(), EXISTS (SELECT 1 FROM pb.jobs j WHERE j.id = t.last_job AND j.state IN \
             ('waiting', 'running'))
        FROM fn.triggers t WHERE enabled AND kind = 'schedule' AND next_at <= now() \
             ORDER BY next_at LIMIT 100 FOR UPDATE OF t SKIP LOCKED"
        ))
        .await?;
    for row in &rows {
        let (id, function, at, now): (String, String, DateTime<Utc>, DateTime<Utc>) =
            (row.get(0), row.get(1), row.get(6), row.get(7));
        let next = match times::next(
            row.get::<_, Option<String>>(2).as_deref(),
            row.get(3),
            &row.get::<_, String>(4),
            Some(at),
            now,
        ) {
            Ok(next) => Some(next),
            Err(error) => {
                tracing::error!(function, %error, "a schedule has no next time");
                None
            }
        };
        // its last run is still going: this time is skipped
        let job = if row.get(8) {
            None
        } else {
            let data: Option<Value> = row.get(5);
            Jobs::enqueue(
                &tx,
                &NewJob {
                    started_by: "schedule".into(),
                    unique_key: Some(format!("{id}:{}", at.timestamp())),
                    ..NewJob::new(RUN_JOB, function, json!({"data": data, "schedule": id}))
                },
            )
            .await?
        };
        tx.run(sql!(
            "UPDATE fn.triggers SET next_at = {next}, last_job = \
             coalesce({job}, last_job), last_at = CASE WHEN {job}::text IS NULL THEN last_at ELSE \
             now() END WHERE id = {id}"
        ))
        .await?;
    }
    tx.commit().await?;
    Ok(rows.len())
}
