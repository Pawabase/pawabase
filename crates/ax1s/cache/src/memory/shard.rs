//! One part of the memory cache: a dense list of entries, a table that finds them, and a clock
//! hand that looks for an entry nobody used lately.

use hashbrown::HashTable;
use parking_lot::RwLock;
use std::{
    borrow::Borrow,
    sync::atomic::{AtomicBool, AtomicU64, Ordering::Relaxed},
};

/// The time of an entry that stays until it is removed.
pub(crate) const NEVER: u64 = u64::MAX;

/// On cache lines of its own, so that threads in different shards do not slow each other down.
#[repr(align(128))]
pub(super) struct Shard<K, V> {
    pub core: RwLock<Core<K, V>>,
    pub hits: AtomicU64,
    pub misses: AtomicU64,
}

impl<K, V> Shard<K, V> {
    pub fn new() -> Self {
        Self { core: RwLock::default(), hits: AtomicU64::new(0), misses: AtomicU64::new(0) }
    }
}

pub(super) struct Slot<K, V> {
    pub key: K,
    pub value: V,
    pub hash: u64,
    pub gone: u64,
    pub weight: usize,
    pub used: AtomicBool,
}

impl<K, V> Slot<K, V> {
    pub fn alive(&self, now: u64) -> bool {
        self.gone > now
    }
}

pub(super) struct Core<K, V> {
    table: HashTable<u32>,
    pub slots: Vec<Slot<K, V>>,
    /// Whether anything in here was ever given a time. Without one the clock is not read.
    pub expiring: bool,
    hand: usize,
    broom: usize,
}

impl<K, V> Default for Core<K, V> {
    fn default() -> Self {
        Self { table: HashTable::new(), slots: Vec::new(), expiring: false, hand: 0, broom: 0 }
    }
}

impl<K, V> Core<K, V> {
    pub fn find<Q: Eq + ?Sized>(&self, hash: u64, key: &Q) -> Option<usize>
    where
        K: Borrow<Q>,
    {
        self.table
            .find(hash, |&at| self.slots[at as usize].key.borrow() == key)
            .map(|&at| at as usize)
    }

    pub fn push(&mut self, slot: Slot<K, V>) {
        let (at, slots) = (self.slots.len() as u32, &self.slots);
        self.table.insert_unique(slot.hash, at, |&at| slots[at as usize].hash);
        self.slots.push(slot);
    }

    /// Puts a new entry where another one was. The hand has just passed there, so the new entry is
    /// the last one it comes to.
    pub fn put_over(&mut self, at: usize, slot: Slot<K, V>) -> Slot<K, V> {
        self.unlink(at);
        let slots = &self.slots;
        self.table.insert_unique(slot.hash, at as u32, |&at| slots[at as usize].hash);
        std::mem::replace(&mut self.slots[at], slot)
    }

    pub fn take(&mut self, at: usize) -> Slot<K, V> {
        self.unlink(at);
        let last = self.slots.len() - 1;
        if at != last {
            // The last entry moves into the hole.
            let hash = self.slots[last].hash;
            if let Some(moved) = self.table.find_mut(hash, |&i| i as usize == last) {
                *moved = at as u32;
            }
        }
        self.slots.swap_remove(at)
    }

    fn unlink(&mut self, at: usize) {
        let hash = self.slots[at].hash;
        if let Ok(entry) = self.table.find_entry(hash, |&i| i as usize == at) {
            entry.remove();
        }
    }

    /// Which entry to let go of: the next one that expired, or was not used since the hand was
    /// here last. There must be at least one entry.
    pub fn victim(&mut self, now: u64) -> usize {
        loop {
            if self.hand >= self.slots.len() {
                self.hand = 0;
            }
            let at = self.hand;
            self.hand += 1;
            let slot = &mut self.slots[at];
            if !slot.alive(now) || !std::mem::take(slot.used.get_mut()) {
                return at;
            }
        }
    }

    /// Looks at the next entry, and takes it out if its time is over.
    pub fn sweep(&mut self, now: u64) -> Option<Slot<K, V>> {
        if self.broom >= self.slots.len() {
            self.broom = 0;
        }
        if self.slots.get(self.broom)?.alive(now) {
            self.broom += 1;
            return None;
        }
        Some(self.take(self.broom))
    }

    pub fn mark(&self, at: usize) {
        // Most reads find it marked already, and then nothing is written.
        let used = &self.slots[at].used;
        if !used.load(Relaxed) {
            used.store(true, Relaxed);
        }
    }
}
