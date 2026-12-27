//! Numbers taken every half minute, and what is out of the ordinary.
//!
//! [`collect`] measures what the program costs, how Postgres is doing and who is connected, and
//! writes that to `control.metrics`. [`unusual`] looks once a minute at the requests and writes
//! what it finds to `control.detections`. Studio draws both.

mod collect;
mod program;
mod unusual;

use ax1s_db::{Executor, sql};
use std::{sync::Arc, time::Duration};

use crate::engine::App;
use chrono::{DateTime, Utc};

const EVERY: Duration = Duration::from_secs(30);

/// Numbers as they are written down: where each is from, its name, its value.
pub type Measured = Vec<(String, String, f64)>;

/// Starts measuring. A failure is only worth a debug line: the next turn is half a minute away.
pub fn start(app: &Arc<App>) {
    let app = app.clone();
    tokio::spawn(async move {
        let mut before = collect::Before::default();
        let mut turn = 0u32;
        loop {
            if let Err(error) = collect::collect(&app, &mut before).await {
                tracing::debug!(error = error.message, "numbers could not be taken");
            }
            if turn % 2 == 1
                && let Err(error) = unusual::look(&app).await
            {
                tracing::debug!(error = error.message, "could not look for anything unusual");
            }
            turn += 1;
            tokio::time::sleep(EVERY).await;
        }
    });
}

/// Writes numbers down, all under the same time.
pub async fn keep(
    db: &dyn Executor,
    at: DateTime<Utc>,
    measured: Measured,
) -> crate::engine::Result<()> {
    if measured.is_empty() {
        return Ok(());
    }
    let sources: Vec<&String> = measured.iter().map(|(source, _, _)| source).collect();
    let names: Vec<&String> = measured.iter().map(|(_, name, _)| name).collect();
    let values: Vec<f64> = measured.iter().map(|(_, _, value)| *value).collect();
    db.run(sql!(
        "INSERT INTO control.metrics
            SELECT {at}, * FROM unnest({sources}::text[], {names}::text[], {values}::float8[])"
    ))
    .await?;
    Ok(())
}
