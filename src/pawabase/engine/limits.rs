//! Counting requests in memory: at most so many in a window, per word (an address, an account).
//!
//! Each server counts for itself, so with two servers twice as many get through. That is enough
//! to stop guessing and floods, which is what it is for.

use std::{
    collections::HashMap,
    sync::{Mutex, MutexGuard},
    time::{Duration, Instant},
};

use crate::engine::{Error, Result};

/// With more words than this, those whose window ended are let go of.
const MOST_WORDS: usize = 100_000;

/// When the window ends, and how often the word was used in it.
type Used = (Instant, u32);

#[derive(Default)]
pub struct Limits(Mutex<HashMap<String, Used>>);

impl Limits {
    /// Counts one more for `key`.
    ///
    /// # Errors
    ///
    /// A 429 when that is more than `most` in this window, with when to come back.
    pub fn hit(&self, key: String, most: u32, window: Duration) -> Result<()> {
        let now = Instant::now();
        let mut held = self.held();
        if held.len() > MOST_WORDS {
            held.retain(|_, (ends, _)| *ends > now);
        }
        let entry = held.entry(key).or_insert((now + window, 0));
        if entry.0 <= now {
            *entry = (now + window, 0);
        }
        entry.1 += 1;
        if entry.1 > most {
            return Err(Error::too_many(
                "Too many requests. Try again in a little while.",
                (entry.0 - now).as_secs().max(1),
            ));
        }
        Ok(())
    }

    /// How long until `key` may be used again, when it was used more than `most` times.
    pub fn over(&self, key: &str, most: u32) -> Option<Duration> {
        let now = Instant::now();
        self.held()
            .get(key)
            .filter(|(ends, used)| *used > most && *ends > now)
            .map(|(ends, _)| *ends - now)
    }

    /// Starts again for `key`, for example after the right password.
    pub fn forget(&self, key: &str) {
        self.held().remove(key);
    }

    fn held(&self) -> MutexGuard<'_, HashMap<String, Used>> {
        self.0.lock().unwrap_or_else(|error| error.into_inner())
    }
}
