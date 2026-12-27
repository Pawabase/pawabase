//! Cron and intervals, with time zones, across one server or many.
//!
//! ```no_run
//! use ax1s_core::Result;
//! use ax1s_scheduler::Scheduler;
//!
//! async fn beat() -> Result {
//!     println!("still here");
//!     Ok(())
//! }
//!
//! async fn send_report() -> Result {
//!     Ok(())
//! }
//!
//! #[tokio::main]
//! async fn main() -> Result {
//!     Scheduler::new()
//!         .zone("Africa/Lagos")
//!         .every("30s", "heartbeat", beat)
//!         .cron("0 9 * * mon-fri", "daily report", send_report)
//!         .run()
//!         .await
//! }
//! ```
//!
//! - A run that is still going is never started a second time.
//! - A time that was missed, because the program was not running, is not made up for.
//! - A wrong expression, zone, duration or name is an error from [`run`](Scheduler::run) and
//!   [`start`](Scheduler::start), not a job that never runs.
//! - A job that fails or panics is logged, and runs again at its next time.
//! - With [`once_across`](Scheduler::once_across), only one of many servers runs each time.

pub mod claims;
mod cron;
mod engine;
mod handle;
mod job;
mod schedule;
mod scheduler;
mod task;

pub use chrono_tz::Tz;
pub use claims::{Claims, IntoClaims, Memory};
pub use cron::CronTimes;
pub use handle::Handle;
pub use job::JobState;
pub use schedule::Interval;
pub use scheduler::Scheduler;
pub use task::{Run, Task};

#[cfg(feature = "db")]
pub use claims::Database;
#[cfg(feature = "redis")]
pub use claims::Redis;

/// A moment in the zone of the scheduler.
pub type DateTime = chrono::DateTime<Tz>;

/// Runs the examples of the README.
#[cfg(doctest)]
#[doc = include_str!("../README.md")]
struct Readme;
