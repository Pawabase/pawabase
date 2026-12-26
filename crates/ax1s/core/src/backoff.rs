//! Waiting longer after each failure, and never all at the same moment.

use crate::IntoDuration;
use std::time::Duration;

/// How long to wait before trying again.
///
/// ```
/// use ax1s_core::Backoff;
/// let backoff = Backoff::new("1s", "1m").exact();
/// assert_eq!(backoff.wait(1).as_secs(), 1);
/// assert_eq!(backoff.wait(3).as_secs(), 4);
/// assert_eq!(backoff.wait(50).as_secs(), 60);
/// ```
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Backoff {
    first: Duration,
    most: Duration,
    jitter: bool,
}

impl Backoff {
    /// Waits `first`, then twice as long each time, and never longer than `most`.
    pub fn new(first: impl IntoDuration, most: impl IntoDuration) -> Self {
        Self { first: first.into_duration(), most: most.into_duration(), jitter: true }
    }

    /// The same wait for everyone. Without this, up to a quarter is taken off by chance, so that
    /// things that failed together do not come back together.
    pub fn exact(mut self) -> Self {
        self.jitter = false;
        self
    }

    /// The wait after this many failures, counted from 1.
    pub fn wait(&self, failures: u32) -> Duration {
        let factor = 1u32.checked_shl(failures.saturating_sub(1)).unwrap_or(u32::MAX);
        let wait = self.first.saturating_mul(factor).min(self.most);
        if self.jitter { wait.mul_f64(1.0 - fastrand::f64() * 0.25) } else { wait }
    }
}

impl Default for Backoff {
    /// From one second up to an hour.
    fn default() -> Self {
        Self::new("1s", "1h")
    }
}
