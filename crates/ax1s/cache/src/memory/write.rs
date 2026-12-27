//! How entries get in and out: every change goes through here, and keeps to the limits.

use super::{
    Memory,
    shard::{Core, NEVER, Shard, Slot},
};
use std::{
    borrow::Borrow,
    hash::{BuildHasher, Hash},
    sync::atomic::{AtomicBool, Ordering::Relaxed},
    time::Duration,
};

impl<K: Hash + Eq, V> Memory<K, V> {
    /// Writes without disturbing whoever is loading this key.
    pub(crate) fn put(&self, key: K, value: V, ttl: Option<Duration>) {
        let now = if ttl.is_some() { self.now() } else { 0 };
        let gone = until(now, ttl);
        self.change(key, now, |_| ((), Some((value, gone))));
    }

    /// Looks at what is there and says what to put in its place, as one step. `now` may be 0 when
    /// what is put in has no time; the clock is then read only if something else in there has one.
    pub(crate) fn change<R>(
        &self,
        key: K,
        now: u64,
        decide: impl FnOnce(Option<(&V, u64)>) -> (R, Option<(V, u64)>),
    ) -> R {
        let hash = self.hasher.hash_one(&key);
        // Old entries are dropped after the lock is let go: their `drop` may be slow.
        let (mut old, mut replaced, mut swept) = (None, None, [None, None]);
        let mut core = self.shard(hash).core.write();
        let now = if core.expiring && now == 0 { self.now() } else { now };
        let at = core.find(hash, &key);
        let present = at.map(|at| &core.slots[at]).filter(|slot| slot.alive(now));
        let (result, new) = decide(present.map(|slot| (&slot.value, slot.gone)));
        let Some((value, gone)) = new else { return result };

        let weight = self.weigh.as_ref().map_or(0, |weigh| weigh(&key, &value));
        core.expiring |= gone != NEVER;
        if self.max == 0 || weight > self.max_weight {
            old = at.map(|at| self.take(&mut core, at));
        } else if let Some(at) = at {
            let slot = &mut core.slots[at];
            replaced = Some(std::mem::replace(&mut slot.value, value));
            slot.gone = gone;
            *slot.used.get_mut() = true;
            let before = std::mem::replace(&mut slot.weight, weight);
            self.weighs(before, weight);
        } else {
            let slot = Slot { key, value, hash, gone, weight, used: AtomicBool::new(false) };
            if self.full(1, weight) && !core.slots.is_empty() {
                let at = core.victim(now);
                let out = core.put_over(at, slot);
                self.weighs(out.weight, weight);
                old = Some(out);
            } else {
                core.push(slot);
                self.len.fetch_add(1, Relaxed);
                self.weighs(0, weight);
            }
        }
        if core.expiring {
            for out in &mut swept {
                *out = core.sweep(now).inspect(|slot| self.left(slot));
            }
        }
        drop(core);
        self.trim();
        drop((old, replaced, swept));
        result
    }

    /// Takes from the shards in turn until everything is within the limits again.
    fn trim(&self) {
        while self.full(0, 0) {
            let first = self.next.fetch_add(1, Relaxed);
            let took = (0..self.shards.len()).find_map(|step| {
                let shard = &self.shards[first.wrapping_add(step) % self.shards.len()];
                let mut core = shard.core.write();
                if core.slots.is_empty() {
                    return None;
                }
                let now = if core.expiring { self.now() } else { 0 };
                let at = core.victim(now);
                let slot = self.take(&mut core, at);
                drop(core);
                Some(slot)
            });
            if took.is_none() {
                return;
            }
        }
    }

    pub(super) fn look<Q: Hash + Eq + ?Sized, R>(
        &self,
        key: &Q,
        see: impl FnOnce(&V) -> R,
    ) -> Option<R>
    where
        K: Borrow<Q>,
    {
        let hash = self.hasher.hash_one(key);
        let core = self.shard(hash).core.read();
        let slot = &core.slots[core.find(hash, key)?];
        self.alive(slot).then(|| see(&slot.value))
    }

    pub(super) fn take(&self, core: &mut Core<K, V>, at: usize) -> Slot<K, V> {
        let slot = core.take(at);
        self.left(&slot);
        slot
    }

    // The counts change while the shard is locked, so nothing is taken off before it was added.
    fn left(&self, slot: &Slot<K, V>) {
        self.len.fetch_sub(1, Relaxed);
        self.weighs(slot.weight, 0);
    }

    fn weighs(&self, before: usize, after: usize) {
        if before != after {
            self.weight.fetch_add(after.wrapping_sub(before), Relaxed);
        }
    }

    fn full(&self, more: usize, weight: usize) -> bool {
        self.len() + more > self.max
            || (self.weigh.is_some()
                && self.weight.load(Relaxed).saturating_add(weight) > self.max_weight)
    }

    pub(super) fn alive(&self, slot: &Slot<K, V>) -> bool {
        slot.gone == NEVER || slot.alive(self.now())
    }

    /// The time on the clock of this cache, never 0.
    pub(crate) fn now(&self) -> u64 {
        self.start.elapsed().as_nanos() as u64 + 1
    }

    pub(super) fn shard(&self, hash: u64) -> &Shard<K, V> {
        // The table uses the lowest bits and the seven highest; these are in between.
        &self.shards[(hash >> 40) as usize & (self.shards.len() - 1)]
    }
}

/// When something kept for this long from `now` on is gone.
pub(crate) fn until(now: u64, ttl: Option<Duration>) -> u64 {
    let nanos = |ttl: Duration| u64::try_from(ttl.as_nanos()).unwrap_or(NEVER);
    ttl.map_or(NEVER, |ttl| now.saturating_add(nanos(ttl)))
}
