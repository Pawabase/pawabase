//! What all clones of a cache share: loads that are going on, counts, and whether the store works.

use crate::{flights::Flights, text::now};
use ax1s_core::{Error, Kind};
use std::{
    cell::Cell,
    sync::{
        Arc,
        atomic::{AtomicU64, AtomicUsize, Ordering::Relaxed},
    },
};

/// How long `get_or` leaves a store alone that could not be reached, in milliseconds.
const REST: u64 = 1_000;

/// What a [`Cache`](crate::Cache) did so far, in this process.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[non_exhaustive]
pub struct Stats {
    /// Reads that found something.
    pub hits: u64,
    /// Reads that found nothing, or only something too old.
    pub misses: u64,
    /// How many times `get_or` ran a loader.
    pub loads: u64,
    /// How many times `get_or` had to do without the store because it failed.
    pub failures: u64,
    /// How many entries there are, when they are in memory.
    pub size: Option<usize>,
}

#[derive(Default)]
pub(crate) struct Shared {
    pub flights: Flights<String, Arc<str>>,
    pub hits: Counter,
    pub misses: Counter,
    pub loads: Counter,
    failures: AtomicU64,
    down_until: AtomicU64,
    warned: AtomicU64,
}

impl Shared {
    /// Whether the store could not be reached just now.
    pub fn down(&self) -> bool {
        let until = self.down_until.load(Relaxed);
        until != 0 && until > now()
    }

    /// The store failed, and we go on without it. Says so at most once a second.
    pub fn failed(&self, error: &Error) {
        let now = now();
        self.failures.fetch_add(1, Relaxed);
        if matches!(error.kind(), Kind::Unavailable | Kind::Timeout) {
            self.down_until.store(now + REST, Relaxed);
        }
        let last = self.warned.load(Relaxed);
        if now >= last + 1_000 && self.warned.compare_exchange(last, now, Relaxed, Relaxed).is_ok()
        {
            tracing::warn!(?error, "The cache failed. Going on without it.");
        }
    }

    pub fn stats(&self, size: Option<usize>) -> Stats {
        Stats {
            hits: self.hits.sum(),
            misses: self.misses.sum(),
            loads: self.loads.sum(),
            failures: self.failures.load(Relaxed),
            size,
        }
    }
}

/// A count spread over a few cache lines, so that threads do not wait for each other to count.
#[derive(Default)]
pub(crate) struct Counter([Cell128; 16]);

#[derive(Default)]
#[repr(align(128))]
struct Cell128(AtomicU64);

impl Counter {
    pub fn add(&self, count: u64) {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        thread_local!(static MINE: Cell<usize> = Cell::new(NEXT.fetch_add(1, Relaxed) % 16));
        self.0[MINE.get()].0.fetch_add(count, Relaxed);
    }

    fn sum(&self) -> u64 {
        self.0.iter().map(|cell| cell.0.load(Relaxed)).sum()
    }
}
