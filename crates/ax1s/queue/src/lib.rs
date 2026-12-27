//! Background jobs: push a struct, and a worker runs it, now or later, and again when it failed.
//!
//! Jobs are kept in memory, Redis, Postgres, MySQL or SQLite. The code that pushes and runs them
//! is the same.
//!
//! ```
//! use ax1s_queue::{Job, Queue, Result, Task, Worker};
//! use serde::{Deserialize, Serialize};
//!
//! #[derive(Serialize, Deserialize, Job)]
//! struct WelcomeEmail {
//!     to: String,
//! }
//!
//! async fn send_welcome(job: Task<WelcomeEmail>) -> Result {
//!     println!("Welcome, {}!", job.to);
//!     Ok(())
//! }
//!
//! # #[tokio::main]
//! # async fn main() -> Result {
//! let queue = Queue::memory();
//! queue.push(WelcomeEmail { to: "ada@example.com".into() }).await?;
//! queue.push(WelcomeEmail { to: "bob@example.com".into() }).delay("10m").retries(5).await?;
//!
//! let worker = Worker::new(queue).on(send_welcome).concurrency(50).timeout("30s");
//! # let soon = tokio::time::sleep(std::time::Duration::from_millis(50));
//! # worker.run_until(soon).await?;
//! # if false {
//! # let worker = Worker::new(Queue::memory());
//! worker.run().await?;
//! # }
//! # Ok(())
//! # }
//! ```
//!
//! **A job can run twice.** When a worker dies in the middle of one, another runs it again. Write
//! jobs so that this does no harm.

// Lets the derive say `::ax1s_queue` inside this package too.
extern crate self as ax1s_queue;

#[cfg(feature = "db")]
mod db;
mod job;
mod memory;
mod push;
mod queue;
#[cfg(feature = "redis")]
mod redis;
mod signal;
pub mod store;
mod task;
mod worker;

#[cfg(feature = "db")]
pub use self::db::{Database, OpenDatabase};
#[cfg(feature = "redis")]
pub use self::redis::{OpenRedis, Redis};
pub use ax1s_core::{Backoff, Error, Id, Result};
pub use ax1s_queue_macros::Job;
pub use job::Job;
pub use memory::Memory;
pub use push::{Push, PushMany};
pub use queue::{Failed, Queue};
pub use signal::{Listener, Signal};
pub use store::{Counts, Entry, Pushed, State, Store};
pub use task::Task;
pub use worker::Worker;

/// Compiles the examples of the README.
#[cfg(doctest)]
#[doc = include_str!("../README.md")]
struct Readme;
