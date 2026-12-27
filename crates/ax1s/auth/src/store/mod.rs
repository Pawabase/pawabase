//! Where everything is kept: sessions, codes, passkeys, keys.

#[cfg(feature = "db")]
mod db;
mod memory;
#[cfg(feature = "redis")]
mod redis;

use ax1s_core::{Error, Result};
use serde::{Serialize, de::DeserializeOwned};
use std::{
    pin::Pin,
    sync::Arc,
    time::{Duration, SystemTime, UNIX_EPOCH},
};

/// What a [`Backend`] gives back.
pub type Answer<'a, T> = Pin<Box<dyn Future<Output = Result<T>> + Send + 'a>>;

/// For ever, as far as a store is concerned: it is a number that all databases take.
pub const FOREVER: i64 = 1 << 52;

/// One thing in a store.
#[derive(Debug, Clone, PartialEq)]
pub struct Record {
    /// Its name, one of a kind: `session:…`. At most 512 bytes.
    pub name: String,
    /// Whose it is, with the kind in front: `session:42`. Empty when it is nobody's.
    pub owner: String,
    /// What it says, in JSON.
    pub data: String,
    /// Goes up with every change.
    pub version: i64,
    /// When it is over, in milliseconds since 1970. From then on it is not there.
    pub ends: i64,
}

/// A place to keep records. There are four here: [`Store::memory`], `Store::redis` and
/// `Store::db` for three databases. Implement it for another, and use it with [`Store::new`].
pub trait Backend: Send + Sync + 'static {
    /// Puts it in if there is none with this name. Says whether it did.
    fn add<'a>(&'a self, record: &'a Record) -> Answer<'a, bool>;
    /// Puts it in, over what is there.
    fn put<'a>(&'a self, record: &'a Record) -> Answer<'a, ()>;
    /// The record with this name, unless it is over.
    fn get<'a>(&'a self, name: &'a str) -> Answer<'a, Option<Record>>;
    /// Replaces the record if it still has the version before `record.version`.
    fn swap<'a>(&'a self, record: &'a Record) -> Answer<'a, bool>;
    /// Removes it and gives it. Of many who ask at once, one gets it.
    fn take<'a>(&'a self, name: &'a str) -> Answer<'a, Option<Record>>;
    /// Everything of this owner.
    fn list<'a>(&'a self, owner: &'a str) -> Answer<'a, Vec<Record>>;
    /// Counts one more under this name, and says how many, and when the count starts again. The
    /// first of a window decides when that is.
    fn hit<'a>(&'a self, name: &'a str, ends: i64) -> Answer<'a, (i64, i64)>;
}

/// Where everything is kept. A clone is the same store.
///
/// ```
/// use ax1s_auth::Store;
///
/// let store = Store::memory(); // for tests, and for one server that may forget
/// ```
#[derive(Clone)]
pub struct Store(Arc<dyn Backend>);

impl Store {
    /// In this program. It is all gone when the program ends.
    pub fn memory() -> Self {
        Self::new(memory::Memory::default())
    }

    /// In Redis: `redis://…`, `rediss://…` or `redis-cluster://one:7000,two:7000`. Passkeys and
    /// API keys are kept here too, so let Redis write to disk.
    #[cfg(feature = "redis")]
    pub async fn redis(url: &str) -> Result<Self> {
        Ok(Self::new(redis::Redis::connect(url).await?))
    }

    /// In a table of your database, which it makes.
    #[cfg(feature = "db")]
    pub async fn db(db: &ax1s_db::Db) -> Result<Self> {
        Ok(Self::new(db::Table::open(db).await?))
    }

    /// In a place of your own.
    pub fn new(backend: impl Backend) -> Self {
        Self(Arc::new(backend))
    }

    /// Reads something, together with its record, which [`Store::change`] takes back.
    pub(crate) async fn get<T: DeserializeOwned>(&self, name: &str) -> Result<Option<(T, Record)>> {
        self.0.get(name).await?.map(read).transpose()
    }

    pub(crate) async fn add(
        &self,
        name: &str,
        owner: &str,
        ends: i64,
        value: &impl Serialize,
    ) -> Result<bool> {
        self.0.add(&record(name, owner, ends, value)?).await
    }

    pub(crate) async fn put(
        &self,
        name: &str,
        owner: &str,
        ends: i64,
        value: &impl Serialize,
    ) -> Result {
        self.0.put(&record(name, owner, ends, value)?).await
    }

    /// Writes a changed value, unless someone else changed it since it was read.
    pub(crate) async fn change(&self, old: &Record, value: &impl Serialize) -> Result<bool> {
        let data = serde_json::to_string(value)?;
        self.0.swap(&Record { data, version: old.version + 1, ..old.clone() }).await
    }

    pub(crate) async fn take<T: DeserializeOwned>(&self, name: &str) -> Result<Option<T>> {
        Ok(self.0.take(name).await?.map(read).transpose()?.map(|(value, _)| value))
    }

    pub(crate) async fn remove(&self, name: &str) -> Result<bool> {
        Ok(self.0.take(name).await?.is_some())
    }

    pub(crate) async fn list<T: DeserializeOwned>(&self, owner: &str) -> Result<Vec<(T, Record)>> {
        self.0.list(owner).await?.into_iter().map(read).collect()
    }

    /// Removes everything of an owner but one, and says how many that were.
    pub(crate) async fn remove_all(&self, owner: &str, except: Option<&str>) -> Result<usize> {
        let names = self.0.list(owner).await?.into_iter().map(|record| record.name);
        let mut count = 0;
        for name in names.filter(|name| except != Some(name)) {
            count += usize::from(self.remove(&name).await?);
        }
        Ok(count)
    }

    pub(crate) async fn hit(&self, name: &str, window: Duration) -> Result<(i64, i64)> {
        self.0.hit(name, after(window)).await
    }
}

fn record(name: &str, owner: &str, ends: i64, value: &impl Serialize) -> Result<Record> {
    if name.len() > 512 || owner.len() > 512 {
        return Err(Error::invalid("This name is too long."));
    }
    let data = serde_json::to_string(value)?;
    Ok(Record { name: name.into(), owner: owner.into(), data, version: 1, ends })
}

fn read<T: DeserializeOwned>(record: Record) -> Result<(T, Record)> {
    Ok((serde_json::from_str(&record.data)?, record))
}

/// Milliseconds since 1970.
pub(crate) fn now() -> i64 {
    let time = SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default();
    time.as_millis() as i64
}

pub(crate) fn after(time: Duration) -> i64 {
    now().saturating_add(i64::try_from(time.as_millis()).unwrap_or(FOREVER)).min(FOREVER)
}
