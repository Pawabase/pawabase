//! The request log: gathered in memory, written once a second.
//!
//! A request must not wait for its own log line, so [`Log::write`] only puts it in memory. Beside
//! the lines there are counts, which stay exact when a flood of requests is thinned out:
//!
//! | Table              | What it holds                                                        |
//! |--------------------|----------------------------------------------------------------------|
//! | `control.requests` | Requests, one line each, up to 5,000 a second                        |
//! | `control.minutes`  | Every request, counted by the minute                                 |
//! | `control.sums`     | The same by part of the server and kind of status                    |
//! | `control.dims`     | Counted by route, address, key, country, status and program           |
//! | `control.lines`    | What the parts and people's functions wrote                          |
//! | `control.error_groups` | Failures, the same ones together                                 |

mod dimensions;
mod line;
pub mod naming;
mod person;
mod store;

use std::{
    collections::HashMap,
    sync::{Arc, Mutex, MutexGuard},
    time::Duration,
};

use crate::engine::{App, trace};
use chrono::{DateTime, DurationRound, TimeDelta, Utc};

use crate::control::{metrics, store::usage};
use dimensions::Dimensions;
pub use line::Line;
use naming::known_as;

/// More lines than this are not held; those requests are only counted by the minute.
const MOST_HELD: usize = 50_000;
const WRITE_EVERY: Duration = Duration::from_secs(1);
/// Counts by route, address and so on are many rows, so they are written every so many seconds.
const DIMENSIONS_EVERY: u64 = 5;

/// How many requests a minute had, how many failed, and their milliseconds together.
#[derive(Default)]
struct Minute {
    count: i64,
    errors: i64,
    ms: i64,
}

/// What came in since the last time it was written down.
#[derive(Default)]
struct Held {
    lines: Vec<Line>,
    minutes: HashMap<DateTime<Utc>, Minute>,
}

#[derive(Default)]
pub struct Log {
    held: Mutex<Held>,
    dimensions: Mutex<Dimensions>,
}

/// The lock, also when a thread stopped badly while it had it: a log line may be lost, but
/// logging must not stop with it.
fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(|error| error.into_inner())
}

/// The start of the minutes `minutes` long that `at` falls in.
fn start_of(at: DateTime<Utc>, minutes: i64) -> DateTime<Utc> {
    at.duration_trunc(TimeDelta::minutes(minutes)).unwrap_or(at)
}

impl Log {
    /// Starts the log and the tasks that write it down, tidy it and measure the program.
    pub fn start(app: &Arc<App>) -> Arc<Self> {
        let log = Arc::new(Self::default());
        app.people.add(person::Logs);
        tokio::spawn({
            let (log, app) = (log.clone(), app.clone());
            async move {
                let mut beat = 0u64;
                loop {
                    tokio::time::sleep(WRITE_EVERY).await;
                    beat += 1;
                    log.write_down(&app, beat.is_multiple_of(DIMENSIONS_EVERY)).await;
                }
            }
        });
        app.every("10s", "counting usage", |app| async move { usage::count(&app).await });
        app.every("1m", "measuring usage", |app| async move { usage::measure(&app).await });
        app.every("5m", "old requests", |app| async move { store::tidy(&app).await });
        metrics::start(app);
        log
    }

    /// Adds a request. Only touches memory.
    pub fn write(&self, line: Line) {
        let mut held = lock(&self.held);
        let minute = held.minutes.entry(start_of(line.at, 1)).or_default();
        minute.count += 1;
        minute.errors += i64::from(line.status >= 500);
        minute.ms += i64::from(line.us / 1000);
        if held.lines.len() < MOST_HELD {
            held.lines.push(line);
        }
    }

    /// Writes down all that is held. For when the server stops.
    pub async fn finish(&self, app: &App) {
        self.write_down(app, true).await;
        if let Err(error) = usage::count(app).await {
            eprintln!("usage could not be written down: {}", error.message);
        }
    }

    /// Takes what is held and writes it to the database.
    ///
    /// When the database is away it is lost: the log must not fill the memory while it waits.
    async fn write_down(&self, app: &App, with_dimensions: bool) {
        let held = std::mem::take(&mut *lock(&self.held));
        let (said, counts) = trace::take();
        if !held.lines.is_empty() {
            lock(&self.dimensions).gather(&held.lines);
        }
        let dimensions = if with_dimensions {
            std::mem::take(&mut *lock(&self.dimensions))
        } else {
            Dimensions::default()
        };
        if held.minutes.is_empty() && said.is_empty() && counts.is_empty() && dimensions.is_empty()
        {
            return;
        }

        let work = async {
            let db = &app.db;
            store::requests(db, &held).await?;
            store::dimensions(db, dimensions).await?;
            store::lines(db, &said).await?;
            store::errors(db, &held.lines, &said).await?;
            let measured = counts
                .into_iter()
                .map(|((source, name), value)| {
                    (known_as(source).to_owned(), name.to_owned(), value)
                })
                .collect();
            metrics::keep(db, Utc::now(), measured).await
        };
        if let Err(error) = work.await {
            // Not through `tracing`: that line would come back here and fail again.
            eprintln!("requests could not be logged: {}", error.message);
        }
    }
}
