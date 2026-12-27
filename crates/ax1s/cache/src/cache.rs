//! `Cache`: where it keeps things, and its options.

use crate::{
    memory::Memory,
    shared::{Shared, Stats},
    store::Store,
    stores,
};
use ax1s_core::{Error, IntoDuration, IntoSize, Result};
use std::{fmt, sync::Arc, time::Duration};

/// A cache for anything `serde` can write, kept in memory, Redis, a database or your own store.
///
/// Cloning gives another handle on the same cache. Each handle has its own prefix, times and tags:
///
/// ```
/// # #[tokio::main(flavor = "current_thread")] async fn main() -> ax1s_core::Result {
/// use ax1s_cache::Cache;
///
/// let cache = Cache::memory(10_000).ttl("5m").prefix("app:");
/// let codes = cache.clone().ttl("30s").prefix("app:codes:");
///
/// codes.set("ada", 1234).await?;                                   // app:codes:ada
/// cache.set_for("banner", "Hello", "1h").await?;                   // a time of its own
/// cache.tag("user:42").set("profile:42", "Ada").await?;            // can be removed by its tag
/// cache.remove_tag("user:42").await?;
///
/// assert!(!cache.contains("profile:42").await?);
/// # Ok(()) }
/// ```
#[derive(Clone)]
pub struct Cache {
    pub(crate) store: Arc<dyn Store>,
    pub(crate) shared: Arc<Shared>,
    pub(crate) near: Option<Arc<Memory<String, Arc<str>>>>,
    pub(crate) near_ttl: Duration,
    pub(crate) prefix: Arc<str>,
    pub(crate) ttl: Option<Duration>,
    pub(crate) stale: Duration,
    pub(crate) tags: Vec<String>,
}

impl Cache {
    /// In the memory of this process, for at most this many entries.
    pub fn memory(max: usize) -> Self {
        Self::custom(stores::memory::MemoryStore::new(max))
    }

    /// In the memory of this process, taking up to about this much of it: `"64mb"`.
    pub fn memory_up_to(size: impl IntoSize) -> Self {
        Self::custom(stores::memory::MemoryStore::sized(size.into_size()))
    }

    /// In Redis: `redis://127.0.0.1:6379`. Everything goes under the prefix `cache:`, unless you
    /// choose another with [`Cache::prefix`].
    #[cfg(feature = "redis")]
    pub async fn redis(url: &str) -> Result<Self> {
        Ok(Self::custom(stores::redis::RedisStore::connect(url).await?).prefix("cache:"))
    }

    /// In the tables `ax1s_cache` and `ax1s_cache_tags` of a database. They are made if needed.
    #[cfg(feature = "db")]
    pub async fn db(db: &ax1s_db::Db) -> Result<Self> {
        Ok(Self::custom(stores::db::DbStore::open(db).await?))
    }

    /// In a place of your own.
    pub fn custom(store: impl Store) -> Self {
        Self {
            store: Arc::new(store),
            shared: Arc::default(),
            near: None,
            near_ttl: Duration::ZERO,
            prefix: "".into(),
            ttl: None,
            stale: Duration::ZERO,
            tags: Vec::new(),
        }
    }

    /// How long values are kept, unless [`Cache::set_for`] says otherwise. Without it they stay
    /// until they are removed or, in memory, until there is no more room.
    pub fn ttl(mut self, ttl: impl IntoDuration) -> Self {
        self.ttl = Some(ttl.into_duration());
        self
    }

    /// Goes in front of every key and tag. [`Cache::clear`] removes only what is under it.
    pub fn prefix(mut self, prefix: impl Into<String>) -> Self {
        self.prefix = prefix.into().into();
        self
    }

    /// Lets [`Cache::get_or`] use a value for this much longer after its time is over. One caller
    /// loads the new value while the others go on with the old one, and if loading fails, that one
    /// gets the old value too. It is only for values that have a time, and not for whole numbers.
    pub fn stale(mut self, extra: impl IntoDuration) -> Self {
        self.stale = extra.into_duration();
        self
    }

    /// Keeps up to this many values in memory for a moment, in front of a store that is further
    /// away. What another server changes is then seen after that moment.
    ///
    /// Clones made after this share the memory in front, so call it where you make the cache.
    pub fn near(mut self, max: usize, ttl: impl IntoDuration) -> Self {
        self.near = Some(Arc::new(Memory::new(max)));
        self.near_ttl = ttl.into_duration();
        self
    }

    /// The same cache, marking what it keeps with a tag. Call it again for more tags.
    pub fn tag(&self, tag: impl AsRef<str>) -> Self {
        let mut cache = self.clone();
        cache.tags.push(self.tag_name(tag.as_ref()));
        cache
    }

    /// Hits, misses, loads and size.
    pub fn stats(&self) -> Stats {
        self.shared.stats(self.store.size())
    }

    pub(crate) fn tag_name(&self, tag: &str) -> String {
        format!("{}#tag:{tag}", self.prefix)
    }

    pub(crate) fn key(&self, key: &str) -> Result<String> {
        let full = [&self.prefix, key].concat();
        check(&full)?;
        self.tags.iter().try_for_each(|tag| check(tag))?;
        Ok(full)
    }
}

/// Whether a key or tag will do. The same limit everywhere, so that a cache can move to another store.
pub(crate) fn check(key: &str) -> Result {
    match key.len() {
        1..=500 => Ok(()),
        0 => Err(Error::invalid("A key in a cache cannot be empty.")),
        _ => Err(Error::invalid(
            "A key or tag in a cache can be at most 500 bytes, with its prefix.",
        )),
    }
}

impl fmt::Debug for Cache {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Cache")
            .field("prefix", &self.prefix)
            .field("ttl", &self.ttl)
            .field("stats", &self.stats())
            .finish_non_exhaustive()
    }
}
