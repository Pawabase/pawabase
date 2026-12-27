//! Counting by hand, where a middleware does not fit.

use std::{
    collections::HashMap,
    hash::{BuildHasher, RandomState},
    sync::{Mutex, MutexGuard},
    time::{Duration, Instant},
};

const SHARDS: usize = 32;
/// With more keys than this in one shard, those whose time is over are let go of.
const MANY: usize = 4096;

/// Counts how often something happened within a time, in this process: tries at a password,
/// messages in a channel. For whole routes there is [`Limit`](crate::Limit).
///
/// ```
/// use ax1s_middleware::Counter;
/// use std::time::Duration;
///
/// let tries = Counter::new();
/// let quarter = Duration::from_secs(900);
/// for _ in 0..5 {
///     tries.hit("ada", 5, quarter).unwrap();
/// }
/// let wait = tries.hit("ada", 5, quarter).unwrap_err();
/// assert!(wait <= quarter);
///
/// tries.forget("ada"); // she got it right
/// assert!(tries.hit("ada", 5, quarter).is_ok());
/// ```
///
/// The time begins with the first one, and when it is over, counting begins anew.
pub struct Counter {
    shards: Box<[Mutex<HashMap<String, Used>>]>,
    hasher: RandomState,
}

#[derive(Clone, Copy)]
struct Used {
    ends: Instant,
    count: u32,
}

impl Default for Counter {
    fn default() -> Self {
        Self::new()
    }
}

impl std::fmt::Debug for Counter {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("Counter")
    }
}

impl Counter {
    /// With nothing counted yet.
    pub fn new() -> Self {
        Self { shards: (0..SHARDS).map(|_| Mutex::default()).collect(), hasher: RandomState::new() }
    }

    fn shard(&self, key: &str) -> MutexGuard<'_, HashMap<String, Used>> {
        let shard = &self.shards[self.hasher.hash_one(key) as usize % SHARDS];
        shard.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
    }

    /// Counts one more. When that is more than `most`, the error is how long to wait.
    pub fn hit(&self, key: &str, most: u32, window: Duration) -> Result<(), Duration> {
        let now = Instant::now();
        let mut shard = self.shard(key);
        if shard.len() >= MANY && !shard.contains_key(key) {
            shard.retain(|_, used| used.ends > now);
        }
        let fresh = Used { ends: now + window, count: 0 };
        let used = match shard.get_mut(key) {
            Some(used) => used,
            None => shard.entry(key.to_owned()).or_insert(fresh),
        };
        if used.ends <= now {
            *used = fresh;
        }
        used.count = used.count.saturating_add(1);
        if used.count > most { Err(used.ends - now) } else { Ok(()) }
    }

    /// How long to wait, when it happened more than `most` times. Counts nothing.
    pub fn over(&self, key: &str, most: u32) -> Option<Duration> {
        let used = *self.shard(key).get(key)?;
        let left = used.ends.checked_duration_since(Instant::now())?;
        (used.count > most && !left.is_zero()).then_some(left)
    }

    /// Begins anew for this key.
    pub fn forget(&self, key: &str) {
        self.shard(key).remove(key);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_window_ends() {
        let counter = Counter::new();
        let short = Duration::from_millis(30);
        assert!(counter.hit("a", 1, short).is_ok() && counter.over("a", 1).is_none());
        assert!(counter.hit("a", 1, short).is_err() && counter.over("a", 1).is_some());
        assert!(counter.hit("b", 1, short).is_ok());
        std::thread::sleep(short);
        assert!(counter.over("a", 1).is_none() && counter.hit("a", 1, short).is_ok());
    }
}
