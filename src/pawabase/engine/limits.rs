//! Counting requests in memory: at most so many in a window, per word (an address, an account).
//!
//! Each server counts for itself, so with two servers twice as many get through. That is enough
//! to stop guessing and floods, which is what it is for.

use std::time::Duration;

use crate::engine::{Error, Result};
use ax1s_middleware::Counter;

#[derive(Default)]
pub struct Limits(Counter);

impl Limits {
    /// Counts one more for `key`.
    ///
    /// # Errors
    ///
    /// A 429 when that is more than `most` in this window, with when to come back.
    pub fn hit(&self, key: &str, most: u32, window: Duration) -> Result<()> {
        self.0.hit(key, most, window).map_err(|wait| {
            Error::too_many(
                "Too many requests. Try again in a little while.",
                wait.as_secs().max(1),
            )
        })
    }

    /// How long until `key` may be used again, when it was used more than `most` times.
    pub fn over(&self, key: &str, most: u32) -> Option<Duration> {
        self.0.over(key, most)
    }

    /// Starts again for `key`, for example after the right password.
    pub fn forget(&self, key: &str) {
        self.0.forget(key);
    }
}
