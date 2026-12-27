//! One functions process that runs.

use std::sync::Mutex;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::time::{Duration, Instant};

use tokio::time::sleep;

use super::Failure;
use crate::functions::state::lock;

/// One process.
pub struct Live {
    pub http: reqwest::Client,
    pub word: String,
    pub running: AtomicUsize,
    pub used: Mutex<Instant>,
    pub over: AtomicBool,
    pub pid: Option<u32>,
}
/// What became of a call that has no answer.
#[derive(Debug)]
pub enum Lost {
    /// Nothing of the call was run, so it may be sent again.
    Unreached,
    /// It was run, or may have been.
    Failed(Failure),
}

impl From<Failure> for Lost {
    fn from(failure: Failure) -> Self {
        Self::Failed(failure)
    }
}
impl Live {
    /// The line to it broke. When it died, that is known a moment later: until then, the next call would be sent to it too.
    pub async fn lost(&self, error: &reqwest::Error) -> Lost {
        for _ in 0..100 {
            if self.over.load(Ordering::Acquire) {
                break;
            }
            sleep(Duration::from_millis(10)).await;
        }
        if error.is_connect() {
            Lost::Unreached
        } else {
            Failure::Crashed("the functions process ended while it ran".into()).into()
        }
    }
}

/// Counts a call as running until it is dropped.
pub struct Running<'a>(pub &'a Live);

impl Drop for Running<'_> {
    fn drop(&mut self) {
        self.0.running.fetch_sub(1, Ordering::AcqRel);
        *lock(&self.0.used) = Instant::now();
    }
}
