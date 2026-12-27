//! A store in this program.

use super::{Answer, Backend, Record, now};
use hashbrown::{HashMap, HashSet};
use parking_lot::Mutex;
use std::future::ready;

#[derive(Default)]
pub(super) struct Memory(Mutex<Kept>);

#[derive(Default)]
struct Kept {
    records: HashMap<String, Record>,
    owners: HashMap<String, HashSet<String>>,
    /// Looks for what is over once there are this many.
    sweep: usize,
}

impl Kept {
    fn get(&self, name: &str) -> Option<&Record> {
        self.records.get(name).filter(|record| record.ends > now())
    }

    fn put(&mut self, record: Record) {
        if self.records.len() >= self.sweep.max(1024) {
            let now = now();
            let over = self.records.values().filter(|record| record.ends <= now);
            for name in over.map(|record| record.name.clone()).collect::<Vec<_>>() {
                self.remove(&name);
            }
            // Twice as many as are left, so that all of it costs little per record.
            self.sweep = self.records.len() * 2;
        }
        self.remove(&record.name);
        if !record.owner.is_empty() {
            self.owners.entry(record.owner.clone()).or_default().insert(record.name.clone());
        }
        self.records.insert(record.name.clone(), record);
    }

    fn remove(&mut self, name: &str) -> Option<Record> {
        let record = self.records.remove(name)?;
        if let Some(names) = self.owners.get_mut(&record.owner) {
            names.remove(name);
            if names.is_empty() {
                self.owners.remove(&record.owner);
            }
        }
        (record.ends > now()).then_some(record)
    }
}

impl Backend for Memory {
    fn add<'a>(&'a self, record: &'a Record) -> Answer<'a, bool> {
        let mut kept = self.0.lock();
        let new = kept.get(&record.name).is_none();
        if new {
            kept.put(record.clone());
        }
        Box::pin(ready(Ok(new)))
    }

    fn put<'a>(&'a self, record: &'a Record) -> Answer<'a, ()> {
        self.0.lock().put(record.clone());
        Box::pin(ready(Ok(())))
    }

    fn get<'a>(&'a self, name: &'a str) -> Answer<'a, Option<Record>> {
        Box::pin(ready(Ok(self.0.lock().get(name).cloned())))
    }

    fn swap<'a>(&'a self, record: &'a Record) -> Answer<'a, bool> {
        let mut kept = self.0.lock();
        let same = kept.get(&record.name).is_some_and(|old| old.version + 1 == record.version);
        if same {
            kept.put(record.clone());
        }
        Box::pin(ready(Ok(same)))
    }

    fn take<'a>(&'a self, name: &'a str) -> Answer<'a, Option<Record>> {
        Box::pin(ready(Ok(self.0.lock().remove(name))))
    }

    fn list<'a>(&'a self, owner: &'a str) -> Answer<'a, Vec<Record>> {
        let kept = self.0.lock();
        let names = kept.owners.get(owner).into_iter().flatten();
        let list = names.filter_map(|name| kept.get(name).cloned()).collect();
        Box::pin(ready(Ok(list)))
    }

    fn hit<'a>(&'a self, name: &'a str, ends: i64) -> Answer<'a, (i64, i64)> {
        let mut kept = self.0.lock();
        let mut record = kept.get(name).cloned().unwrap_or_else(|| Record {
            name: name.into(),
            owner: String::new(),
            data: "0".into(),
            version: 0,
            ends,
        });
        record.version += 1;
        let count = (record.version, record.ends);
        kept.put(record);
        Box::pin(ready(Ok(count)))
    }
}
