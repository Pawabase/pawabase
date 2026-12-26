//! Answers, kept as long as they say they may be.

use crate::{Kind, Record};
use std::{
    collections::HashMap,
    sync::{Mutex, MutexGuard, PoisonError},
    time::{Duration, Instant},
};

/// Nothing is kept longer, whatever it says.
const LONGEST: Duration = Duration::from_secs(86_400);
/// "There is no such name" is kept for a shorter time, because people are often about to add it.
const LONGEST_NOTHING: Duration = Duration::from_secs(300);

#[derive(Debug)]
pub(super) struct Cache {
    most: usize,
    entries: Mutex<HashMap<(String, Kind), Entry>>,
}

#[derive(Debug)]
struct Entry {
    since: Instant,
    until: Instant,
    records: Vec<Record>,
}

impl Cache {
    pub fn new(most: usize) -> Self {
        Self {
            most,
            entries: Mutex::default(),
        }
    }

    fn entries(&self) -> MutexGuard<'_, HashMap<(String, Kind), Entry>> {
        self.entries.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// The records, with the time they still have.
    pub fn get(&self, name: &str, kind: Kind) -> Option<Vec<Record>> {
        let key = (name.to_owned(), kind);
        let now = Instant::now();
        let mut entries = self.entries();
        let entry = entries.get(&key)?;
        if entry.until <= now {
            entries.remove(&key);
            return None;
        }
        let age = Duration::from_secs(now.duration_since(entry.since).as_secs());
        let mut records = entry.records.clone();
        for record in &mut records {
            record.ttl = record.ttl.saturating_sub(age);
        }
        Some(records)
    }

    /// Keeps an answer, also an empty one.
    pub fn put(&self, name: String, kind: Kind, records: &[Record], keep: Duration) {
        let keep = keep.min(if records.is_empty() {
            LONGEST_NOTHING
        } else {
            LONGEST
        });
        let since = Instant::now();
        let mut entries = self.entries();
        let key = (name, kind);
        if keep.is_zero() {
            entries.remove(&key);
            return;
        }
        if entries.len() >= self.most && !entries.contains_key(&key) {
            make_room(&mut entries, since);
        }
        entries.insert(
            key,
            Entry {
                since,
                until: since + keep,
                records: records.to_vec(),
            },
        );
    }
}

/// Drops what is over, and otherwise the eighth that would be over first.
fn make_room(entries: &mut HashMap<(String, Kind), Entry>, now: Instant) {
    let before = entries.len();
    entries.retain(|_, entry| entry.until > now);
    if entries.len() < before {
        return;
    }
    let mut ends: Vec<Instant> = entries.values().map(|entry| entry.until).collect();
    if ends.is_empty() {
        return;
    }
    let eighth = ends.len() / 8;
    let (_, &mut last, _) = ends.select_nth_unstable(eighth);
    let mut drop = eighth + 1;
    entries.retain(|_, entry| {
        let goes = drop > 0 && entry.until <= last;
        drop -= usize::from(goes);
        !goes
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::Data;

    #[test]
    fn it_forgets_in_time_and_stays_small() {
        let cache = Cache::new(16);
        let record = Record::new("a", "1h", Data::txt("x"));
        let keep = |name: &str, time| {
            cache.put(name.into(), Kind::Txt, std::slice::from_ref(&record), time)
        };
        keep("short", Duration::from_millis(20));
        keep("never", Duration::ZERO);
        assert!(cache.get("short", Kind::Txt).is_some());
        assert!(cache.get("short", Kind::A).is_none());
        assert!(cache.get("never", Kind::Txt).is_none());
        std::thread::sleep(Duration::from_millis(30));
        assert!(cache.get("short", Kind::Txt).is_none());

        for number in 0..100 {
            keep(&number.to_string(), Duration::from_secs(60 + number));
            assert!(cache.entries().len() <= 16);
        }
        assert!(cache.get("99", Kind::Txt).is_some());

        cache.put("none".into(), Kind::A, &[], LONGEST);
        let until = cache.entries()[&("none".to_owned(), Kind::A)].until;
        assert!(until <= Instant::now() + LONGEST_NOTHING);
    }
}
