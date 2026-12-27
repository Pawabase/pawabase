//! The typed cache in memory.

use ax1s_cache::{Cache, Memory};
use ax1s_core::{Error, Kind, Result};
use std::{
    sync::{
        Arc,
        atomic::{AtomicUsize, Ordering::SeqCst},
    },
    time::Duration,
};
use tokio::{task::JoinSet, time::sleep};

#[test]
fn reads_what_was_written() {
    let cache: Memory<String, u32> = Memory::new(100);
    cache.set("a", 1);
    cache.set("a", 2);
    assert_eq!((cache.get("a"), cache.get("b"), cache.len()), (Some(2), None, 1));
    assert_eq!((cache.remove("a"), cache.remove("a")), (Some(2), None));
    cache.set("a", 3);
    cache.set("b", 3);
    cache.retain(|key, _| key == "b");
    assert!(cache.contains("b") && !cache.contains("a"));
    cache.clear();
    assert!(cache.is_empty());
    let stats = cache.stats();
    assert_eq!((stats.hits, stats.misses, stats.size), (1, 1, 0));
}

#[test]
fn is_never_larger_than_asked_and_uses_all_of_it() {
    let cache: Memory<u64, u64> = Memory::new(10_000);
    (0..10_000u64).for_each(|n| cache.set(n, n));
    assert!((0..10_000u64).all(|n| cache.get(&n) == Some(n)), "all of them fit");
    for n in 10_000..50_000u64 {
        cache.set(n, n);
        assert_eq!(cache.len(), 10_000);
    }
    let off: Memory<u64, u64> = Memory::new(0);
    off.set(1u64, 1);
    assert_eq!(off.get(&1), None);
}

#[test]
fn lets_go_of_what_was_not_used() {
    let cache: Memory<u64, u64> = Memory::new(100);
    (0..100u64).for_each(|n| cache.set(n, n));
    for n in 100..150u64 {
        (0..50).for_each(|used| assert_eq!(cache.get(&used), Some(used)));
        cache.set(n, n);
    }
    assert!((0..50).all(|n| cache.contains(&n)), "what is used stays");
    assert!((50..100).all(|n| !cache.contains(&n)), "what is not goes");
}

#[test]
fn weight_has_a_limit_too() {
    let cache = Memory::<u64, Vec<u8>>::new(100_000).max_weight("1mb", |_, v| v.len());
    for n in 0..5_000u64 {
        cache.set(n, vec![0; 1024]);
        assert!(cache.stats().weight <= 1 << 20);
    }
    assert_eq!(cache.len(), 1024);
    cache.set(1u64, vec![0; 2 << 20]);
    assert!(!cache.contains(&1), "too heavy to keep at all");
    cache.set(1u64, vec![0; 1 << 20]);
    assert!(cache.stats().weight <= 1 << 20);
    cache.clear();
    assert_eq!(cache.stats().weight, 0);
}

#[test]
fn what_expired_is_not_given_and_makes_room() {
    let cache: Memory<u64, u64> = Memory::new(1_000).ttl("50ms");
    (0..500u64).for_each(|n| cache.set(n, n));
    cache.set_for(1_000u64, 1, "1h");
    assert_eq!(cache.get(&1), Some(1));
    std::thread::sleep(Duration::from_millis(60));
    assert_eq!((cache.get(&1), cache.get(&1_000)), (None, Some(1)));
    assert_eq!(cache.remove(&2), None);
    (0..4_000u64).for_each(|n| cache.set_for(2_000 + n % 100, n, "1h"));
    assert_eq!(cache.len(), 101, "swept while writing");
}

#[test]
fn many_threads_keep_the_counts_right() {
    let cache: Memory<u64, u64> = Memory::new(2_000).max_weight("30kb", |_, _| 16);
    std::thread::scope(|scope| {
        for seed in 0..8 {
            let cache = &cache;
            scope.spawn(move || {
                for n in 0..30_000u64 {
                    let key = (n * 7 + seed * 13) % 5_000;
                    match n % 5 {
                        0 => drop(cache.remove(&key)),
                        1 => cache.set_for(key, key, "1ms"),
                        2 | 3 => cache.set(key, key),
                        _ => assert!(cache.get(&key).is_none_or(|value| value == key)),
                    }
                }
            });
        }
    });
    let stats = cache.stats();
    assert!(stats.size <= 1_920 && stats.weight == stats.size * 16, "{stats:?}");
    let mut left = 0;
    cache.retain(|_, _| {
        left += 1;
        false
    });
    assert_eq!((left, cache.len(), cache.stats().weight), (stats.size, 0, 0));
}

#[tokio::test(flavor = "multi_thread")]
async fn a_hundred_wait_for_one_load() -> Result {
    let cache = Arc::new(Memory::<String, u32>::new(10));
    let loads = Arc::new(AtomicUsize::new(0));
    // First it fails: all of them hear why, and it is not kept.
    for fails in [true, false] {
        let mut tasks = JoinSet::new();
        for _ in 0..100 {
            let (cache, loads) = (cache.clone(), loads.clone());
            tasks.spawn(async move {
                let load = async || {
                    loads.fetch_add(1, SeqCst);
                    sleep(Duration::from_millis(100)).await;
                    if fails { Err(Error::not_found("No.").code("no")) } else { Ok(7) }
                };
                cache.get_or("a", load).await
            });
        }
        for result in tasks.join_all().await {
            match result {
                Ok(value) => assert_eq!((fails, value), (false, 7)),
                Err(error) => {
                    assert!(fails);
                    assert_eq!((error.kind(), error.code_str()), (Kind::NotFound, "no"));
                }
            }
        }
    }
    assert_eq!(loads.load(SeqCst), 2);
    assert_eq!(cache.get("a"), Some(7));
    Ok(())
}

#[tokio::test]
async fn another_takes_over_when_the_loader_is_dropped() -> Result {
    let cache = Arc::new(Memory::<String, u32>::new(10));
    let slow = tokio::spawn({
        let cache = cache.clone();
        async move { cache.get_or("a", async || std::future::pending().await).await }
    });
    sleep(Duration::from_millis(20)).await;
    let waiting = tokio::spawn({
        let cache = cache.clone();
        async move { cache.get_or("a", async || Ok(2)).await }
    });
    sleep(Duration::from_millis(20)).await;
    assert!(!waiting.is_finished());
    slow.abort();
    assert_eq!(waiting.await??, 2);
    Ok(())
}

#[tokio::test]
async fn a_change_while_loading_is_not_undone() -> Result {
    let cache = Memory::<String, u32>::new(10);
    let loaded = cache.get_or("a", async || {
        cache.remove("a");
        Ok(1)
    });
    assert_eq!(loaded.await?, 1);
    assert_eq!(cache.get("a"), None, "it was read before the change");

    let cache = Cache::memory(10);
    let loaded = cache.get_or("a", async || {
        cache.remove("a").await?;
        Ok(1)
    });
    assert_eq!(loaded.await?, 1);
    assert_eq!(cache.get::<u32>("a").await?, None);
    Ok(())
}

#[tokio::test]
async fn a_cache_can_be_limited_by_size() -> Result {
    let cache = Cache::memory_up_to("1mb");
    for n in 0..2_000 {
        cache.set(format!("{n}"), "x".repeat(1024)).await?;
    }
    let size = cache.stats().size.unwrap_or_default();
    assert!((800..1024).contains(&size), "{size}");
    Ok(())
}
