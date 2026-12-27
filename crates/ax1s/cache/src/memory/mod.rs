//! The typed cache in memory: no serialising, no waiting, reads side by side.

mod load;
mod shard;
mod write;

use crate::flights::Flights;
use ax1s_core::{IntoDuration, IntoSize};
use hashbrown::DefaultHashBuilder;
use shard::Shard;
use std::{
    borrow::Borrow,
    hash::{BuildHasher, Hash},
    sync::atomic::{AtomicUsize, Ordering::Relaxed},
    time::{Duration, Instant},
};

pub(crate) use write::until;

type Weigh<K, V> = Box<dyn Fn(&K, &V) -> usize + Send + Sync>;

/// A cache in memory for one type of value.
///
/// Reading gives a clone, so put big values in an [`Arc`](std::sync::Arc). To share the cache
/// itself, put it in an `Arc` or a `static`. When it is full, it lets go of what was not used
/// lately. Expired entries are never given, and are cleared away bit by bit while you write.
///
/// ```
/// use ax1s_cache::Memory;
///
/// let cache: Memory<String, u32> = Memory::new(10_000).ttl("5m");
/// cache.set("ada", 36);
/// cache.set_for("code", 1234, "30s");
///
/// assert_eq!(cache.get("ada"), Some(36));
/// assert_eq!(cache.get("bob"), None);
/// ```
pub struct Memory<K, V> {
    shards: Box<[Shard<K, V>]>,
    hasher: DefaultHashBuilder,
    start: Instant,
    ttl: Option<Duration>,
    max: usize,
    max_weight: usize,
    weigh: Option<Weigh<K, V>>,
    len: AtomicUsize,
    weight: AtomicUsize,
    next: AtomicUsize,
    flights: Flights<K, V>,
}

/// What a [`Memory`] cache did so far.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct MemoryStats {
    /// Reads that found something.
    pub hits: u64,
    /// Reads that found nothing.
    pub misses: u64,
    /// How many entries there are.
    pub size: usize,
    /// What they weigh, when [`Memory::max_weight`] is used.
    pub weight: usize,
}

impl<K: Hash + Eq, V> Memory<K, V> {
    /// A cache for at most this many entries.
    pub fn new(max: usize) -> Self {
        let threads = std::thread::available_parallelism().map_or(4, |n| n.get());
        let wanted = (threads * 4).next_power_of_two().min(256);
        // Small caches get fewer shards: each needs enough entries to choose from.
        let shards = match (max / 128).min(wanted) {
            0 => 1,
            n => 1 << n.ilog2(),
        };
        Self {
            shards: (0..shards).map(|_| Shard::new()).collect(),
            hasher: DefaultHashBuilder::default(),
            start: Instant::now(),
            ttl: None,
            max: max.min(u32::MAX as usize),
            max_weight: usize::MAX,
            weigh: None,
            len: AtomicUsize::new(0),
            weight: AtomicUsize::new(0),
            next: AtomicUsize::new(0),
            flights: Flights::default(),
        }
    }

    /// How long entries stay, when [`Memory::set_for`] does not say. Without it they stay until
    /// there is no more room.
    pub fn ttl(mut self, ttl: impl IntoDuration) -> Self {
        self.ttl = Some(ttl.into_duration());
        self
    }

    /// Also limits what all entries weigh together. An entry heavier than that is not kept.
    ///
    /// ```
    /// use ax1s_cache::Memory;
    /// let pages = Memory::<String, String>::new(100_000)
    ///     .max_weight("64mb", |url, page| url.len() + page.len());
    /// ```
    pub fn max_weight(
        mut self,
        max: impl IntoSize,
        weigh: impl Fn(&K, &V) -> usize + Send + Sync + 'static,
    ) -> Self {
        self.max_weight = max.into_size();
        self.weigh = Some(Box::new(weigh));
        self
    }

    /// The value of this key.
    pub fn get<Q: Hash + Eq + ?Sized>(&self, key: &Q) -> Option<V>
    where
        K: Borrow<Q>,
        V: Clone,
    {
        let hash = self.hasher.hash_one(key);
        let shard = self.shard(hash);
        let core = shard.core.read();
        if let Some(at) = core.find(hash, key)
            && self.alive(&core.slots[at])
        {
            core.mark(at);
            shard.hits.fetch_add(1, Relaxed);
            return Some(core.slots[at].value.clone());
        }
        shard.misses.fetch_add(1, Relaxed);
        None
    }

    /// Whether there is a value. This does not count as using it.
    pub fn contains<Q: Hash + Eq + ?Sized>(&self, key: &Q) -> bool
    where
        K: Borrow<Q>,
    {
        self.look(key, |_| ()).is_some()
    }

    /// Keeps a value, in place of one that is there.
    pub fn set(&self, key: impl Into<K>, value: V) {
        self.write(key.into(), value, self.ttl);
    }

    /// Keeps a value with a time of its own.
    pub fn set_for(&self, key: impl Into<K>, value: V, ttl: impl IntoDuration) {
        self.write(key.into(), value, Some(ttl.into_duration()));
    }

    fn write(&self, key: K, value: V, ttl: Option<Duration>) {
        self.flights.forget(&key);
        self.put(key, value, ttl);
    }

    /// Takes a value out.
    pub fn remove<Q: Hash + Eq + ?Sized>(&self, key: &Q) -> Option<V>
    where
        K: Borrow<Q>,
    {
        self.flights.forget(key);
        let hash = self.hasher.hash_one(key);
        let mut core = self.shard(hash).core.write();
        let at = core.find(hash, key)?;
        let slot = self.take(&mut core, at);
        drop(core);
        self.alive(&slot).then_some(slot.value)
    }

    /// Keeps only the entries for which this is true. It looks at every entry.
    pub fn retain(&self, mut keep: impl FnMut(&K, &V) -> bool) {
        self.flights.forget_where(|_, _| true);
        for shard in &self.shards {
            let mut old = Vec::new();
            let mut core = shard.core.write();
            let mut at = 0;
            while let Some(slot) = core.slots.get(at) {
                if keep(&slot.key, &slot.value) {
                    at += 1;
                } else {
                    old.push(self.take(&mut core, at));
                }
            }
            drop(core);
        }
    }

    /// Takes everything out.
    pub fn clear(&self) {
        self.flights.forget_where(|_, _| true);
        for shard in &self.shards {
            let mut core = shard.core.write();
            let old = std::mem::take(&mut *core);
            let weight = old.slots.iter().map(|slot| slot.weight).sum::<usize>();
            self.len.fetch_sub(old.slots.len(), Relaxed);
            self.weight.fetch_sub(weight, Relaxed);
            drop(core);
        }
    }

    /// How many entries there are. Some may have expired without being cleared away yet.
    pub fn len(&self) -> usize {
        self.len.load(Relaxed)
    }

    /// Whether there is nothing in it.
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// Hits, misses and size.
    pub fn stats(&self) -> MemoryStats {
        let sum = |count: fn(&Shard<K, V>) -> u64| self.shards.iter().map(count).sum();
        MemoryStats {
            hits: sum(|shard| shard.hits.load(Relaxed)),
            misses: sum(|shard| shard.misses.load(Relaxed)),
            size: self.len(),
            weight: self.weight.load(Relaxed),
        }
    }
}
