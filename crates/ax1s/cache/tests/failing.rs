//! A cache that fails must not break the app.

use ax1s_cache::{Answer, Cache, Item, Store};
use ax1s_core::{Error, Kind, Result};
use std::{
    sync::{
        Arc,
        atomic::{AtomicUsize, Ordering::SeqCst},
    },
    time::Duration,
};

/// A store that cannot be reached, and counts how often it was asked.
struct Down(Arc<AtomicUsize>);

impl Down {
    fn fail<T: Send + 'static>(&self) -> Answer<'_, T> {
        self.0.fetch_add(1, SeqCst);
        Box::pin(async { Err(Error::unavailable("It is down.")) })
    }
}

impl Store for Down {
    fn get<'a>(&'a self, _: &'a str) -> Answer<'a, Option<Arc<str>>> {
        self.fail()
    }
    fn set<'a>(&'a self, _: &'a [Item<'a>]) -> Answer<'a> {
        self.fail()
    }
    fn add<'a>(&'a self, _: Item<'a>) -> Answer<'a, bool> {
        self.fail()
    }
    fn increment<'a>(&'a self, _: &'a str, _: i64, _: Option<Duration>) -> Answer<'a, i64> {
        self.fail()
    }
    fn remove<'a>(&'a self, _: &'a [&'a str]) -> Answer<'a, u64> {
        self.fail()
    }
    fn remove_tag<'a>(&'a self, _: &'a str) -> Answer<'a> {
        self.fail()
    }
    fn clear<'a>(&'a self, _: &'a str) -> Answer<'a> {
        self.fail()
    }
}

#[tokio::test]
async fn it_loads_and_leaves_the_store_alone() -> Result {
    let asked = Arc::new(AtomicUsize::new(0));
    let cache = Cache::custom(Down(asked.clone())).ttl("1m");
    for n in 0..50 {
        assert_eq!(cache.get_or("a", async || Ok(n)).await?, n);
    }
    assert_eq!(asked.load(SeqCst), 1, "not asked again for a while");
    assert_eq!((cache.stats().loads, cache.stats().failures), (50, 1));
    // Without a loader there is nothing else to give, so these say what is wrong.
    assert_eq!(cache.get::<u8>("a").await.unwrap_err().kind(), Kind::Unavailable);
    assert_eq!(cache.remove("a").await.unwrap_err().kind(), Kind::Unavailable);

    // The memory in front still helps.
    let cache = Cache::custom(Down(asked)).near(10, "1m");
    assert_eq!(cache.get_or("a", async || Ok(1)).await?, 1);
    assert_eq!(cache.get_or("a", async || Ok(2)).await?, 1);
    Ok(())
}

#[cfg(feature = "redis")]
#[tokio::test]
async fn an_address_without_redis_is_said_at_once() {
    let error = Cache::redis("redis://127.0.0.1:1").await.unwrap_err();
    assert_eq!(error.kind(), Kind::Unavailable);
}
