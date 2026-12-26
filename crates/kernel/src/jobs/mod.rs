//! One queue, in Postgres, for everything nobody waits for: functions, webhooks, email. Tried
//! again when it fails, and kept as history.
//!
//! A job runs at least once: when the server dies between the work and writing it down, it runs
//! again. A [`Handler`] has to bear that.
//!
//! - `queue` puts jobs in, takes them out and writes down how they ended.
//! - `run` is the loop that works them off.

mod queue;
mod run;

use std::{
    collections::HashMap,
    sync::{Arc, RwLock, atomic::AtomicUsize},
    time::Duration,
};

use chrono::{DateTime, Utc};
use serde_json::Value;
use tokio::sync::Notify;

use crate::App;

/// The longest a job may take; after it another try may start.
pub const LONGEST: Duration = Duration::from_secs(300);

/// A job to put in the queue. Begin with [`NewJob::new`] and change what is different.
#[derive(Clone, Debug)]
pub struct NewJob {
    /// Which [`Handler`] does it.
    pub kind: &'static str,
    /// What it is about: a function's name, a webhook's id.
    pub target: String,
    pub payload: Value,
    /// What asked for it, for the history.
    pub started_by: String,
    pub event_id: Option<String>,
    /// How many functions and events led here.
    pub depth: i32,
    /// With one, the same thing is only queued once.
    pub unique_key: Option<String>,
    /// Not before this. `None`: now.
    pub due_at: Option<DateTime<Utc>>,
    pub max_attempts: i32,
}

impl NewJob {
    pub fn new(kind: &'static str, target: impl Into<String>, payload: Value) -> Self {
        Self {
            kind,
            target: target.into(),
            payload,
            started_by: "queue".into(),
            event_id: None,
            depth: 0,
            unique_key: None,
            due_at: None,
            max_attempts: 5,
        }
    }
}

/// A job taken from the queue.
#[derive(Clone, Debug)]
pub struct Job {
    pub id: String,
    pub kind: String,
    pub target: String,
    pub payload: Value,
    pub started_by: String,
    pub event_id: Option<String>,
    pub depth: i32,
    /// Which try this is, from 1.
    pub attempt: i32,
    pub max_attempts: i32,
    pub created_at: DateTime<Utc>,
}

/// How a try ended.
#[derive(Debug, Default)]
pub struct Outcome {
    pub ok: bool,
    pub result: Option<Value>,
    pub logs: Option<Value>,
    pub error: Option<String>,
    /// Trying again would not help.
    pub give_up: bool,
    /// When to try again, if not at the usual time.
    pub again_in: Option<Duration>,
}

impl Outcome {
    pub fn done(result: Option<Value>) -> Self {
        Self {
            ok: true,
            result,
            ..Self::default()
        }
    }

    pub fn failed(error: impl Into<String>) -> Self {
        Self {
            error: Some(error.into()),
            ..Self::default()
        }
    }
}

/// Does the jobs of one kind. The part it belongs to registers it with [`Jobs::handle`].
#[async_trait::async_trait]
pub trait Handler: Send + Sync {
    /// Does one job. It is stopped after [`LONGEST`]; a panic counts as a failed try.
    async fn run(&self, app: &Arc<App>, job: &Job) -> Outcome;
}

/// The queue as this server sees it. The jobs themselves are in `pb.jobs`.
pub struct Jobs {
    wake: Notify,
    handlers: RwLock<HashMap<&'static str, Arc<dyn Handler>>>,
    /// How many are being done here now.
    running: AtomicUsize,
    /// The most to do here at once.
    at_once: usize,
}

impl Jobs {
    pub fn new(at_once: usize) -> Self {
        Self {
            wake: Notify::new(),
            handlers: RwLock::default(),
            running: AtomicUsize::new(0),
            at_once,
        }
    }

    /// Says who does the jobs of this kind. Jobs that nobody here does are left in the queue.
    pub fn handle(&self, kind: &'static str, handler: impl Handler + 'static) {
        self.handlers
            .write()
            .unwrap()
            .insert(kind, Arc::new(handler));
    }

    /// Something was queued: look now, not at the next tick.
    pub fn wake(&self) {
        self.wake.notify_one();
    }
}
