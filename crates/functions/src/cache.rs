//! `cache`: a little memory the project's functions share. It is this server's own, has a largest size, and is gone when the server restarts.

use std::{collections::HashMap, sync::Mutex, time::{Duration, Instant}};
use kernel::{Error, Result};
use serde_json::{Value, json};
use crate::state::lock;

const LARGEST: usize = 256 << 10;
const MOST: usize = 32 << 20;
const LONGEST: u64 = 30 * 24 * 3600;

#[derive(Default)]
pub struct Cache(Mutex<Held>);
#[derive(Default)]
struct Held { entries: HashMap<String, Entry>, size: usize }
struct Entry { value: Value, size: usize, until: Instant, used: Instant }

impl Held {
    fn get(&mut self, key: &str) -> Option<&mut Entry> {
        let now = Instant::now();
        if self.entries.get(key).is_some_and(|e| e.until <= now) { self.remove(key); }
        let entry = self.entries.get_mut(key)?;
        entry.used = now;
        Some(entry)
    }
    fn remove(&mut self, key: &str) { if let Some(entry) = self.entries.remove(key) { self.size -= entry.size; } }
    fn put(&mut self, key: String, value: Value, until: Instant) {
        self.remove(&key);
        // what an entry costs beside what is in it
        let size = key.len() * 2 + value.to_string().len() + 200;
        if self.size + size > MOST { self.shrink(); }
        self.size += size;
        self.entries.insert(key, Entry { value, size, until, used: Instant::now() });
    }
    /// Lets go of what ran out, then of what was not used for longest, until a quarter is free.
    fn shrink(&mut self) {
        let now = Instant::now();
        let mut keys: Vec<_> = self.entries.iter().map(|(key, e)| (e.until > now, e.used, key.clone())).collect();
        keys.sort();
        for (fresh, _, key) in keys { if fresh && self.size <= MOST / 4 * 3 { break; } self.remove(&key); }
    }
}
impl Cache {
    pub fn get(&self, key: &str) -> Value { lock(&self.0).get(key).map_or(Value::Null, |e| e.value.clone()) }
    pub fn delete(&self, key: &str) { lock(&self.0).remove(key) }
    pub fn set(&self, key: String, value: Value, ttl: Option<u64>) -> Result<()> {
        if value.to_string().len() > LARGEST { return Err(Error::invalid("The cache takes values of up to 256 KB.").code("too_large")); }
        lock(&self.0).put(key, value, until(ttl));
        Ok(())
    }
    /// The time counts from the first one, so "5 a minute" is a minute long.
    pub fn increment(&self, key: String, by: i64, ttl: Option<u64>) -> Result<Value> {
        let mut held = lock(&self.0);
        let (now, until) = match held.get(&key) {
            Some(entry) => (entry.value.as_i64().ok_or_else(|| Error::invalid(format!("\"{key}\" in the cache is not a whole number.")))?, entry.until),
            None => (0, until(ttl)),
        };
        let now = json!(now.saturating_add(by));
        held.put(key, now.clone(), until);
        Ok(now)
    }
}
fn until(ttl: Option<u64>) -> Instant { Instant::now() + Duration::from_secs(ttl.unwrap_or(LONGEST).clamp(1, LONGEST)) }

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn it_never_grows_past_its_size() {
        let cache = Cache::default();
        for i in 0..1000 { cache.set(format!("k{i}"), json!("x".repeat(200_000)), None).unwrap(); }
        let held = lock(&cache.0);
        assert!(held.size <= MOST && held.entries.len() > 50 && held.entries.contains_key("k999"));
        assert_eq!(held.size, held.entries.values().map(|e| e.size).sum::<usize>());
    }
}
