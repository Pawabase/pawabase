//! Counting requests in memory: at most so many in a window, per word (an address, an account).

use std::{collections::HashMap, sync::Mutex, time::{Duration, Instant}};
use crate::{Error, Result};

#[derive(Default)]
pub struct Limits(Mutex<HashMap<String, (Instant, u32)>>);
impl Limits {
    pub fn hit(&self, key: String, most: u32, window: Duration) -> Result<()> {
        let now = Instant::now();
        let mut held = self.0.lock().unwrap_or_else(|e| e.into_inner());
        if held.len() > 100_000 { held.retain(|_, (ends, _)| *ends > now); }
        let entry = held.entry(key).or_insert((now + window, 0));
        if entry.0 <= now { *entry = (now + window, 0); }
        entry.1 += 1;
        if entry.1 > most { return Err(Error::too_many("Too many requests. Try again in a little while.", (entry.0 - now).as_secs().max(1))); }
        Ok(())
    }
    /// How long until `key` may be used again, when it was used more than `most` times.
    pub fn over(&self, key: &str, most: u32) -> Option<Duration> {
        let now = Instant::now();
        self.0.lock().unwrap_or_else(|e| e.into_inner()).get(key).filter(|(ends, n)| *n > most && *ends > now).map(|(ends, _)| *ends - now)
    }
    pub fn forget(&self, key: &str) { self.0.lock().unwrap_or_else(|e| e.into_inner()).remove(key); }
}
