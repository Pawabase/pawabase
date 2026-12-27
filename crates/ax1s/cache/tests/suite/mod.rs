//! What every cache must do, wherever it keeps things.

use ax1s_cache::Cache;
use ax1s_core::{Error, Id, Kind, Result};
use serde::{Deserialize, Serialize};
use std::{
    sync::{
        Arc,
        atomic::{AtomicUsize, Ordering::SeqCst},
    },
    time::Duration,
};
use tokio::{sync::Notify, task::JoinSet, time::sleep, try_join};

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
struct User {
    name: String,
    age: u8,
}

fn ada() -> User {
    User { name: "Ada \u{1f600} ' \" \\ %".into(), age: 36 }
}

/// Runs everything, and fails rather than wait for ever.
pub async fn run_in_time(cache: Cache, other: Cache) -> Result {
    tokio::time::timeout(Duration::from_secs(60), run(cache, other)).await?
}

/// Runs everything side by side, each with a prefix of its own. `other` is the same store, opened
/// a second time, as if by another server.
async fn run(cache: Cache, other: Cache) -> Result {
    let root = format!("t{}:", Id::new());
    let part = |name: &str| cache.clone().prefix(format!("{root}{name}:"));
    let far = |name: &str| other.clone().prefix(format!("{root}{name}:"));
    try_join!(
        keeps(part("keeps")),
        many(part("many")),
        expires(part("expires")),
        adds(part("adds")),
        counts(part("counts")),
        tags(part("tags")),
        clears(part("cle%_[ars]"), cache.clone().prefix(format!("{root}clears"))),
        stale(part("stale").ttl("600ms").stale("1m")),
        loads_once(part("once"), far("once")),
        dropped(part("dropped")),
    )?;
    part("near").near_works(far("near")).await?;
    cache.prefix(root).clear().await
}

async fn keeps(cache: Cache) -> Result {
    assert_eq!(cache.get::<User>("ada").await?, None);
    cache.set("ada", &ada()).await?;
    assert_eq!(cache.get("ada").await?, Some(ada()));
    assert_eq!(cache.get::<User>("ADA").await?, None, "keys differ by case");
    assert_eq!(cache.get::<User>("ada ").await?, None, "and by spaces");
    assert!(cache.get::<Vec<u8>>("ada").await.is_err(), "another type");
    // `get_or` loads again instead.
    assert_eq!(cache.get_or("ada", async || Ok(vec![1u8])).await?, [1]);

    let big = "x".repeat(200_000);
    cache.set("ada", &big).await?;
    assert_eq!(cache.get("ada").await?, Some(big));
    assert!(cache.remove("ada").await?);
    assert!(!cache.remove("ada").await?);
    assert!(!cache.contains("ada").await?);

    assert_eq!(cache.set("k".repeat(501), 1).await.unwrap_err().kind(), Kind::Invalid);
    let longest = "k".repeat(500 - cache_prefix(&cache));
    cache.set(&longest, 1).await?;
    assert_eq!(cache.get_or(&longest, async || Ok(2)).await?, 1);
    Ok(())
}

fn cache_prefix(cache: &Cache) -> usize {
    // "t" + 26 letters + ":" + "keeps:"
    assert!(format!("{cache:?}").contains("keeps:"));
    34
}

async fn many(cache: Cache) -> Result {
    cache.set_many([("a", 1), ("b", 2), ("c", 3)]).await?;
    cache.tag("some").set_many([("d", 4), ("e", 5)]).await?;
    let found = cache.get_many::<i32>(["c", "none", "a", "e"]).await?;
    assert_eq!(found, [Some(3), None, Some(1), Some(5)]);
    assert_eq!(cache.remove_many(["a", "b", "none"]).await?, 2);
    cache.remove_tag("some").await?;
    assert_eq!(cache.get_many::<i32>(["a", "c", "d", "e"]).await?, [None, Some(3), None, None]);
    cache.set_many(Vec::<(String, u8)>::new()).await?;
    assert!(cache.get_many::<u8>(Vec::<String>::new()).await?.is_empty());
    Ok(())
}

async fn expires(cache: Cache) -> Result {
    let cache = cache.ttl("700ms");
    cache.set("short", 1).await?;
    cache.set_for("long", 1, "1m").await?;
    assert!(cache.contains("short").await?);
    sleep(Duration::from_millis(750)).await;
    assert_eq!(cache.get_many::<u8>(["short", "long"]).await?, [None, Some(1)]);
    assert_eq!(cache.get::<u8>("short").await?, None);
    assert!(!cache.remove("short").await?, "what expired is not there");
    Ok(())
}

async fn adds(cache: Cache) -> Result {
    let mut tasks = JoinSet::new();
    for n in 0..20 {
        let cache = cache.clone();
        tasks.spawn(async move { cache.add("one", n, "700ms").await });
    }
    let won = tasks.join_all().await.into_iter().collect::<Result<Vec<_>>>()?;
    assert_eq!(won.iter().filter(|won| **won).count(), 1);
    sleep(Duration::from_millis(750)).await;
    assert!(cache.tag("t").add("one", 7, "1m").await?, "the first one expired");
    assert_eq!(cache.get("one").await?, Some(7));
    cache.remove_tag("t").await?;
    assert!(cache.add("one", 8, "1m").await?);
    Ok(())
}

async fn counts(cache: Cache) -> Result {
    let mut tasks = JoinSet::new();
    for _ in 0..20 {
        let cache = cache.clone();
        tasks.spawn(async move { cache.increment("n", 2, "700ms").await });
    }
    let mut seen = tasks.join_all().await.into_iter().collect::<Result<Vec<_>>>()?;
    seen.sort();
    assert_eq!(seen, (1..=20).map(|n| n * 2).collect::<Vec<_>>());
    assert_eq!(cache.get::<i64>("n").await?, Some(40));
    sleep(Duration::from_millis(750)).await;
    assert_eq!(cache.increment("n", -5, "1m").await?, -5, "it starts again");

    cache.set("n", 10).await?;
    assert_eq!(cache.increment("n", 1, "1m").await?, 11);
    cache.set("text", "abc").await?;
    assert_eq!(cache.increment("text", 1, "1m").await.unwrap_err().kind(), Kind::Invalid);
    assert_eq!(cache.get("text").await?, Some("abc".to_owned()), "and it is still there");
    cache.set("most", i64::MAX).await?;
    assert!(cache.increment("most", 1, "1m").await.is_err());
    assert_eq!(cache.get("most").await?, Some(i64::MAX));
    Ok(())
}

async fn tags(cache: Cache) -> Result {
    let ada = cache.tag("user:1");
    ada.set("profile", 1).await?;
    ada.tag("team").set_for("posts", 2, "1m").await?;
    ada.get_or("loaded", async || Ok(3)).await?;
    cache.tag("team").set("other", 4).await?;
    cache.remove_tag("user:1").await?;
    let found = cache.get_many::<u8>(["profile", "posts", "loaded", "other"]).await?;
    assert_eq!(found, [None, None, None, Some(4)]);
    // A tag can be used again after that.
    ada.set("profile", 5).await?;
    assert_eq!(cache.get("profile").await?, Some(5));
    cache.remove_tag("never used").await
}

async fn clears(cache: Cache, beside: Cache) -> Result {
    cache.set("a", 1).await?;
    beside.set("a", 1).await?;
    cache.clear().await?;
    assert!(!cache.contains("a").await?);
    assert!(beside.contains("a").await?, "only its own prefix");
    Ok(())
}

async fn stale(cache: Cache) -> Result {
    cache.set("v", "old").await?;
    sleep(Duration::from_millis(650)).await;
    assert_eq!(cache.get::<String>("v").await?, None, "`get` gives only what is fresh");

    let old: String = cache.get_or("v", async || Err(Error::unavailable("down"))).await?;
    assert_eq!(old, "old", "better than nothing");

    // The lock of that load is let go in the background. Until then, all go on with the old one.
    while cache.contains("v#lock").await? {
        sleep(Duration::from_millis(5)).await;
    }

    // One loads, and the others do not wait for it.
    let started = Notify::new();
    let loading = cache.get_or("v", async || {
        started.notify_one();
        sleep(Duration::from_millis(100)).await;
        Ok("new".to_owned())
    });
    let meanwhile = async {
        started.notified().await;
        cache.get_or("v", async || panic!("someone is loading already")).await
    };
    let (new, old): (String, String) = try_join!(loading, meanwhile)?;
    assert_eq!((new.as_str(), old.as_str()), ("new", "old"));
    assert_eq!(cache.get("v").await?, Some("new".to_owned()));
    Ok(())
}

async fn loads_once(cache: Cache, other: Cache) -> Result {
    let loads = Arc::new(AtomicUsize::new(0));
    // Memory is not shared, so there the "other server" is left out.
    cache.set("probe", 1).await?;
    let shared = other.contains("probe").await?;
    let mut tasks = JoinSet::new();
    for n in 0..100 {
        let cache = if shared && n % 2 == 1 { other.clone() } else { cache.clone() };
        let loads = loads.clone();
        tasks.spawn(async move {
            let load = async || {
                loads.fetch_add(1, SeqCst);
                sleep(Duration::from_millis(100)).await;
                Ok(ada())
            };
            cache.get_or("ada", load).await
        });
    }
    for user in tasks.join_all().await {
        assert_eq!(user?, ada());
    }
    assert_eq!(loads.load(SeqCst), 1);

    let failed = cache.get_or::<u8, _>("bad", async || Err(Error::conflict("No.").code("no")));
    let error = failed.await.unwrap_err();
    assert_eq!((error.kind(), error.code_str()), (Kind::Conflict, "no"));
    assert_eq!(cache.get_or("bad", async || Ok(1u8)).await?, 1, "an error is not kept");
    Ok(())
}

/// Someone who gives up while loading must not hold up the others, nor another server.
async fn dropped(cache: Cache) -> Result {
    let forever = cache.get_or("v", async || {
        sleep(Duration::from_secs(60)).await;
        Ok(1)
    });
    let gives_up = async {
        let _ = tokio::time::timeout(Duration::from_millis(100), forever).await;
        Ok(())
    };
    let waits = async {
        sleep(Duration::from_millis(30)).await;
        cache.get_or("v", async || Ok(2)).await
    };
    let done = async { try_join!(gives_up, waits) };
    let (_, value) = tokio::time::timeout(Duration::from_secs(3), done).await??;
    assert_eq!(value, 2);
    Ok(())
}

trait Near {
    async fn near_works(self, other: Cache) -> Result;
}

impl Near for Cache {
    async fn near_works(self, other: Cache) -> Result {
        let cache = self.near(100, "500ms").ttl("1m");
        cache.set("v", "one").await?;
        if !other.contains("v").await? {
            return Ok(()); // memory: there is no other server
        }
        other.set("v", "two").await?;
        assert_eq!(cache.get("v").await?, Some("one".to_owned()), "from the memory in front");
        sleep(Duration::from_millis(550)).await;
        assert_eq!(cache.get("v").await?, Some("two".to_owned()), "but not for long");
        assert!(cache.remove("v").await?);
        assert_eq!(cache.get::<String>("v").await?, None, "what we remove is gone at once");

        cache.tag("t").set("v", "three").await?;
        cache.remove_tag("t").await?;
        assert_eq!(cache.get::<String>("v").await?, None);

        // Nothing in front outlives what is behind it.
        cache.set_for("v", "four", "400ms").await?;
        assert!(cache.contains("v").await?);
        sleep(Duration::from_millis(450)).await;
        assert!(!cache.contains("v").await?);

        cache.increment("n", 1, "1m").await?;
        assert_eq!(cache.get("n").await?, Some(1));
        cache.increment("n", 1, "1m").await?;
        assert_eq!(cache.get("n").await?, Some(2));
        Ok(())
    }
}
