//! Reading, writing and removing.

use crate::{
    cache::{Cache, check},
    store::Item,
    text::{Found, Packed, pack, sensible},
};
use ax1s_core::{IntoDuration, Result};
use serde::{Serialize, de::DeserializeOwned};
use std::{sync::Arc, time::Duration};

impl Cache {
    /// The value of this key, if there is one.
    ///
    /// It is an error when the store cannot be reached, or when the value is of another type.
    pub async fn get<T: DeserializeOwned>(&self, key: impl AsRef<str>) -> Result<Option<T>> {
        let key = self.key(key.as_ref())?;
        let found = self.look(&key).await?.filter(Found::fresh);
        self.count(found.is_some() as u64, found.is_none() as u64);
        found.map(|found| found.read(&key)).transpose()
    }

    /// The values of these keys, in the same order, asked for at once.
    pub async fn get_many<T: DeserializeOwned>(
        &self,
        keys: impl IntoIterator<Item = impl AsRef<str>>,
    ) -> Result<Vec<Option<T>>> {
        let keys = self.keys(keys)?;
        let mut found: Vec<Option<Found>> = keys.iter().map(|key| self.look_near(key)).collect();
        let missing: Vec<usize> = (0..keys.len()).filter(|&at| found[at].is_none()).collect();
        if !missing.is_empty() {
            let ask: Vec<&str> = missing.iter().map(|&at| keys[at].as_str()).collect();
            for (at, text) in missing.into_iter().zip(self.store.get_many(&ask).await?) {
                found[at] = text.map(Found::new).filter(Found::fresh);
                if let Some(found) = &found[at] {
                    self.keep_near(&keys[at], &found.text, found.left());
                }
            }
        }
        let hits = found.iter().flatten().count();
        self.count(hits as u64, (keys.len() - hits) as u64);
        let read = |(found, key): (Option<Found>, &String)| found.map(|f| f.read(key)).transpose();
        found.into_iter().zip(&keys).map(read).collect()
    }

    /// Whether there is a value.
    pub async fn contains(&self, key: impl AsRef<str>) -> Result<bool> {
        let key = self.key(key.as_ref())?;
        Ok(self.look(&key).await?.is_some_and(|found| found.fresh()))
    }

    /// Keeps a value, in place of one that is there.
    pub async fn set(&self, key: impl AsRef<str>, value: impl Serialize) -> Result {
        self.write(key.as_ref(), &value, self.ttl).await
    }

    /// Keeps a value with a time of its own.
    pub async fn set_for(
        &self,
        key: impl AsRef<str>,
        value: impl Serialize,
        ttl: impl IntoDuration,
    ) -> Result {
        let ttl = Some(ttl.into_duration());
        self.write(key.as_ref(), &value, ttl).await
    }

    /// Keeps many values at once.
    pub async fn set_many(
        &self,
        values: impl IntoIterator<Item = (impl AsRef<str>, impl Serialize)>,
    ) -> Result {
        let mut packed = Vec::new();
        for (key, value) in values {
            packed.push((self.key(key.as_ref())?, self.pack(&value, self.ttl)?));
        }
        for (key, _) in &packed {
            self.shared.flights.forget(key);
        }
        let items: Vec<Item> = packed.iter().map(|(key, packed)| self.item(key, packed)).collect();
        if !items.is_empty() {
            self.store.set(&items).await?;
        }
        for (key, packed) in &packed {
            self.keep_near(key, &packed.text, packed.keep);
        }
        Ok(())
    }

    /// Keeps a value only if there is none, and says whether it did. Of many that add the same key
    /// at once, on any server, one gets `true`.
    pub async fn add(
        &self,
        key: impl AsRef<str>,
        value: impl Serialize,
        ttl: impl IntoDuration,
    ) -> Result<bool> {
        let ttl = Some(ttl.into_duration());
        let key = self.key(key.as_ref())?;
        // A value that is too old must not be in the way, so this one is kept without extra time.
        let packed = pack(&value, ttl, Duration::ZERO, self.near.is_some())?;
        let added = self.store.add(self.item(&key, &packed)).await?;
        if added {
            self.shared.flights.forget(&key);
            self.keep_near(&key, &packed.text, packed.keep);
        }
        Ok(added)
    }

    /// Adds to a number, and gives what it is now. A missing one starts at 0. The time is for a
    /// new number: one that is there keeps the time it has, so that it can count per minute.
    pub async fn increment(
        &self,
        key: impl AsRef<str>,
        by: i64,
        ttl: impl IntoDuration,
    ) -> Result<i64> {
        let ttl = sensible(ttl.into_duration());
        let key = self.key(key.as_ref())?;
        self.shared.flights.forget(&key);
        let number = self.store.increment(&key, by, Some(ttl)).await;
        self.forget_near(&key);
        number
    }

    /// Removes a value, and says whether there was one.
    pub async fn remove(&self, key: impl AsRef<str>) -> Result<bool> {
        Ok(self.remove_many([key]).await? > 0)
    }

    /// Removes many values at once, and says how many there were.
    pub async fn remove_many(
        &self,
        keys: impl IntoIterator<Item = impl AsRef<str>>,
    ) -> Result<u64> {
        let keys = self.keys(keys)?;
        if keys.is_empty() {
            return Ok(0);
        }
        self.remove_full(&keys.iter().map(String::as_str).collect::<Vec<_>>()).await
    }

    /// Removes everything that was kept with this tag. See [`Cache::tag`].
    ///
    /// A key that was kept with the tag, and later again without it, may be removed too.
    pub async fn remove_tag(&self, tag: impl AsRef<str>) -> Result {
        let tag = self.tag_name(tag.as_ref());
        check(&tag)?;
        self.shared.flights.forget_where(|_, tags| tags.contains(&tag));
        let removed = self.store.remove_tag(&tag).await;
        self.clear_near();
        removed
    }

    /// Removes everything under the prefix of this cache. It may have to look at every key.
    pub async fn clear(&self) -> Result {
        self.shared.flights.forget_where(|key, _| key.starts_with(&*self.prefix));
        let removed = self.store.clear(&self.prefix).await;
        self.clear_near();
        removed
    }

    async fn write<T: Serialize>(&self, key: &str, value: &T, ttl: Option<Duration>) -> Result {
        let key = self.key(key)?;
        let packed = self.pack(value, ttl)?;
        self.shared.flights.forget(&key);
        self.keep(&key, &packed).await
    }

    pub(crate) async fn keep(&self, key: &str, packed: &Packed) -> Result {
        let kept = self.store.set(&[self.item(key, packed)]).await;
        match kept {
            Ok(()) => self.keep_near(key, &packed.text, packed.keep),
            Err(_) => self.forget_near(key),
        }
        kept
    }

    pub(crate) async fn remove_full(&self, keys: &[&str]) -> Result<u64> {
        keys.iter().for_each(|key| self.shared.flights.forget(*key));
        let removed = self.store.remove(keys).await;
        keys.iter().for_each(|key| self.forget_near(key));
        removed
    }

    /// What is there, fresh or not.
    pub(crate) async fn look(&self, key: &str) -> Result<Option<Found>> {
        if let Some(found) = self.look_near(key) {
            return Ok(Some(found));
        }
        let found = self.store.get(key).await?.map(Found::new);
        if let Some(found) = found.as_ref().filter(|found| found.fresh()) {
            self.keep_near(key, &found.text, found.left());
        }
        Ok(found)
    }

    /// What is in the memory in front, if it is fresh. Otherwise the store may have better.
    pub(crate) fn look_near(&self, key: &str) -> Option<Found> {
        self.near.as_ref()?.get(key).map(Found::new).filter(Found::fresh)
    }

    pub(crate) fn pack<T: Serialize>(&self, value: &T, ttl: Option<Duration>) -> Result<Packed> {
        pack(value, ttl, self.stale, self.near.is_some() || !self.stale.is_zero())
    }

    pub(crate) fn count(&self, hits: u64, misses: u64) {
        for (counter, count) in [(&self.shared.hits, hits), (&self.shared.misses, misses)] {
            if count > 0 {
                counter.add(count);
            }
        }
    }

    pub(crate) fn keep_near(&self, key: &str, text: &Arc<str>, keep: Option<Duration>) {
        if let Some(near) = &self.near {
            let keep = keep.map_or(self.near_ttl, |keep| keep.min(self.near_ttl));
            near.set_for(key, text.clone(), keep);
        }
    }

    fn forget_near(&self, key: &str) {
        if let Some(near) = &self.near {
            near.remove(key);
        }
    }

    fn clear_near(&self) {
        if let Some(near) = &self.near {
            near.clear();
        }
    }

    fn item<'a>(&'a self, key: &'a str, packed: &Packed) -> Item<'a> {
        Item { key, value: packed.text.clone(), keep: packed.keep, tags: &self.tags }
    }

    fn keys(&self, keys: impl IntoIterator<Item = impl AsRef<str>>) -> Result<Vec<String>> {
        keys.into_iter().map(|key| self.key(key.as_ref())).collect()
    }
}
