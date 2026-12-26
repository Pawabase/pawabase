//! Counts in this process.

use super::gcra::{Decision, Rate};
use std::{
    collections::HashMap,
    hash::{BuildHasher, RandomState},
    sync::Mutex,
    time::Instant,
};

const SHARDS: usize = 32;
/// Old keys are looked for at most this often, in microseconds.
const SWEEP: u64 = 1_000_000;

/// Who asked, and when they owe nothing any more. In many parts, so that requests seldom wait for
/// each other.
///
/// A key is kept as 128 bits of its hash, made with numbers nobody knows. So a key of any length
/// takes the same small room.
pub(super) struct Memory {
    shards: Box<[Mutex<Shard>]>,
    hashers: [RandomState; 2],
    start: Instant,
    most: usize,
}

#[derive(Default)]
struct Shard {
    keys: HashMap<u128, u64>,
    swept: u64,
}

impl Memory {
    pub(super) fn new(most: usize) -> Self {
        Self {
            shards: (0..SHARDS).map(|_| Mutex::default()).collect(),
            hashers: [RandomState::new(), RandomState::new()],
            start: Instant::now(),
            most: most.div_ceil(SHARDS).max(1),
        }
    }

    pub(super) fn ask(&self, key: &str, rate: Rate) -> Decision {
        self.ask_at(key, rate, self.start.elapsed().as_micros() as u64)
    }

    fn ask_at(&self, key: &str, rate: Rate, now: u64) -> Decision {
        let [low, high] = [0, 1].map(|i| self.hashers[i].hash_one(key));
        let id = u128::from(high) << 64 | u128::from(low);
        let shard = &self.shards[low as usize % SHARDS];
        let mut shard = shard
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());

        let free = shard.keys.get(&id).copied();
        let (allowed, owed) = rate.ask(free.unwrap_or(0).saturating_sub(now));
        if allowed {
            if free.is_none() {
                shard.make_room(now, self.most);
            }
            shard.keys.insert(id, now + owed);
        }
        rate.decision(allowed, owed)
    }

    #[cfg(test)]
    fn len(&self) -> usize {
        self.shards
            .iter()
            .map(|shard| shard.lock().unwrap().keys.len())
            .sum()
    }
}

impl Shard {
    /// Lets go of those who owe nothing. If that is not enough, also of the quarter that owes the
    /// least: many at once, so that a flood of new keys does not make every request slow.
    fn make_room(&mut self, now: u64, most: usize) {
        let full = self.keys.len() >= most;
        if !full && now < self.swept + SWEEP {
            return;
        }
        self.swept = now;
        self.keys.retain(|_, free| *free > now);
        if self.keys.len() >= most {
            let mut times: Vec<u64> = self.keys.values().copied().collect();
            let quarter = times.len() / 4;
            let (_, edge, _) = times.select_nth_unstable(quarter);
            let edge = *edge;
            self.keys.retain(|_, free| *free > edge);
        }
        if self.keys.capacity() > 1024 && self.keys.len() < self.keys.capacity() / 8 {
            self.keys.shrink_to_fit();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    #[test]
    fn keys_are_apart_and_old_ones_go() {
        let memory = Memory::new(10_000);
        let rate = Rate::new(1, Duration::from_secs(1));
        for i in 0..1_000 {
            assert!(memory.ask_at(&i.to_string(), rate, 0).allowed);
        }
        assert!(!memory.ask_at("7", rate, 999_999).allowed);
        assert!(memory.ask_at("7", rate, 1_000_000).allowed);
        for i in 0..1_000 {
            memory.ask_at(&format!("new {i}"), rate, 5_000_000);
        }
        assert!(memory.len() <= 1_000, "{}", memory.len());
    }

    #[test]
    fn a_flood_of_keys_has_an_end() {
        let memory = Memory::new(1_000);
        let rate = Rate::new(5, Duration::from_secs(3600));
        for i in 0..50_000 {
            assert!(memory.ask_at(&i.to_string(), rate, i).allowed);
        }
        assert!(memory.len() <= 1_024, "{}", memory.len());
    }
}
