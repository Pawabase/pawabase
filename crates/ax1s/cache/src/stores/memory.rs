//! In the memory of this process.

use super::not_a_number;
use crate::{
    memory::{Memory, until},
    store::{Answer, Item, Store},
};
use ax1s_core::Result;
use parking_lot::Mutex;
use std::{
    collections::HashMap,
    future::ready,
    sync::{
        Arc,
        atomic::{AtomicBool, Ordering::SeqCst},
    },
    time::Duration,
};

/// What an entry takes beside its key and value, roughly.
const OVERHEAD: usize = 128;

/// Entries hold on to their tags. Removing a tag only marks it, whatever number of entries has it:
/// they are not given any more, and make room in time.
pub(crate) struct MemoryStore {
    entries: Memory<String, Entry>,
    tags: Mutex<Tags>,
}

#[derive(Clone)]
struct Entry {
    text: Arc<str>,
    tags: Box<[Arc<AtomicBool>]>,
}

impl Entry {
    fn valid(&self) -> bool {
        !self.tags.iter().any(|removed| removed.load(SeqCst))
    }
}

#[derive(Default)]
struct Tags {
    names: HashMap<String, Arc<AtomicBool>>,
    clean_at: usize,
}

impl Tags {
    fn get(&mut self, name: &str) -> Arc<AtomicBool> {
        if let Some(tag) = self.names.get(name) {
            return tag.clone();
        }
        if self.names.len() >= self.clean_at {
            // Only we hold these: nothing in the cache has them any more.
            self.names.retain(|_, tag| Arc::strong_count(tag) > 1);
            self.clean_at = self.names.len() * 2 + 64;
        }
        self.names.entry(name.to_owned()).or_default().clone()
    }
}

impl MemoryStore {
    pub fn new(max: usize) -> Self {
        Self { entries: Memory::new(max), tags: Mutex::default() }
    }

    pub fn sized(bytes: usize) -> Self {
        let weigh = |key: &String, entry: &Entry| {
            key.len() + entry.text.len() + entry.tags.len() * size_of::<usize>() + OVERHEAD
        };
        let entries = Memory::new(usize::MAX).max_weight(bytes, weigh);
        Self { entries, tags: Mutex::default() }
    }

    fn entry(&self, item: &Item) -> Entry {
        let tags = if item.tags.is_empty() {
            Box::default()
        } else {
            let mut tags = self.tags.lock();
            item.tags.iter().map(|name| tags.get(name)).collect()
        };
        Entry { text: item.value.clone(), tags }
    }

    fn read(&self, key: &str) -> Option<Arc<str>> {
        self.entries.get(key).filter(Entry::valid).map(|entry| entry.text)
    }

    fn add(&self, item: &Item) -> bool {
        let (entry, now) = (self.entry(item), self.entries.now());
        self.entries.change(item.key.to_owned(), now, |present| match present {
            Some((old, _)) if old.valid() => (false, None),
            _ => (true, Some((entry, until(now, item.keep)))),
        })
    }

    fn increment(&self, key: &str, by: i64, keep: Option<Duration>) -> Result<i64> {
        let now = self.entries.now();
        self.entries.change(key.to_owned(), now, |present| {
            let present = present.filter(|(entry, _)| entry.valid());
            let sum = match present {
                Some((entry, _)) => entry.text.parse::<i64>().ok().and_then(|n| n.checked_add(by)),
                None => Some(by),
            };
            let Some(sum) = sum else { return (Err(not_a_number(key)), None) };
            let (tags, gone) = present.map_or_else(
                || (Box::default(), until(now, keep)),
                |(entry, gone)| (entry.tags.clone(), gone),
            );
            (Ok(sum), Some((Entry { text: sum.to_string().into(), tags }, gone)))
        })
    }

    fn remove_if(&self, key: &str, value: &str) -> bool {
        let now = self.entries.now();
        self.entries.change(key.to_owned(), now, |present| match present {
            Some((entry, _)) if entry.valid() && *entry.text == *value => {
                // Its time is over now, and the sweeping takes it out.
                (true, Some((entry.clone(), now)))
            }
            _ => (false, None),
        })
    }
}

/// Everything here is done at once; there is nothing to wait for.
fn done<'a, T: Send + 'a>(result: Result<T>) -> Answer<'a, T> {
    Box::pin(ready(result))
}

impl Store for MemoryStore {
    fn get<'a>(&'a self, key: &'a str) -> Answer<'a, Option<Arc<str>>> {
        done(Ok(self.read(key)))
    }

    fn get_many<'a>(&'a self, keys: &'a [&'a str]) -> Answer<'a, Vec<Option<Arc<str>>>> {
        done(Ok(keys.iter().map(|key| self.read(key)).collect()))
    }

    fn set<'a>(&'a self, items: &'a [Item<'a>]) -> Answer<'a> {
        for item in items {
            self.entries.put(item.key.to_owned(), self.entry(item), item.keep);
        }
        done(Ok(()))
    }

    fn add<'a>(&'a self, item: Item<'a>) -> Answer<'a, bool> {
        done(Ok(self.add(&item)))
    }

    fn increment<'a>(&'a self, key: &'a str, by: i64, keep: Option<Duration>) -> Answer<'a, i64> {
        done(self.increment(key, by, keep))
    }

    fn remove<'a>(&'a self, keys: &'a [&'a str]) -> Answer<'a, u64> {
        let there = |key: &&&str| self.entries.remove(**key).is_some_and(|entry| entry.valid());
        done(Ok(keys.iter().filter(there).count() as u64))
    }

    fn remove_if<'a>(&'a self, key: &'a str, value: &'a str) -> Answer<'a, bool> {
        done(Ok(self.remove_if(key, value)))
    }

    fn remove_tag<'a>(&'a self, tag: &'a str) -> Answer<'a> {
        if let Some(removed) = self.tags.lock().names.remove(tag) {
            removed.store(true, SeqCst);
        }
        done(Ok(()))
    }

    fn clear<'a>(&'a self, prefix: &'a str) -> Answer<'a> {
        if prefix.is_empty() {
            self.entries.clear();
        } else {
            self.entries.retain(|key, _| !key.starts_with(prefix));
        }
        done(Ok(()))
    }

    fn shared(&self) -> bool {
        false
    }

    fn size(&self) -> Option<usize> {
        Some(self.entries.len())
    }
}
