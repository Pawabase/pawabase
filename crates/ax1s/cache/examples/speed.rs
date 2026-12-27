//! How many operations a second, on this computer:
//! `cargo run --release -p ax1s-cache --all-features --example speed`
//!
//! Redis and the databases are measured when `AX1S_REDIS`, `AX1S_POSTGRES` and `AX1S_MYSQL` hold
//! their addresses.

use ax1s_cache::{Cache, Memory};
use ax1s_core::{Id, Result};
use std::{
    hint::black_box,
    sync::{Arc, Barrier},
    time::{Duration, Instant},
};

const KEYS: u64 = 100_000;
const TIME: Duration = Duration::from_millis(500);

fn main() -> Result {
    println!("Memory<u64, u64>, 100 000 entries, random keys");
    for ttl in [false, true] {
        let mut cache = Memory::<u64, u64>::new(KEYS as usize);
        if ttl {
            cache = cache.ttl("1h");
        }
        (0..KEYS).for_each(|n| cache.set(n, n));
        let name = if ttl { "with a time" } else { "without a time" };
        for threads in [1, 8] {
            let get = threads_for(threads, |n| {
                black_box(cache.get(&(n % KEYS)));
            });
            let set = threads_for(threads, |n| cache.set(n % KEYS, n));
            let full = threads_for(threads, |n| cache.set(n % (KEYS * 100), n));
            show(&format!("{name}, {threads} threads, get"), get);
            show(&format!("{name}, {threads} threads, set, same keys"), set);
            show(&format!("{name}, {threads} threads, set, new keys when full"), full);
        }
    }

    println!("\nCache, a small JSON object, 64 tasks");
    let runtime = tokio::runtime::Builder::new_multi_thread().enable_all().build()?;
    runtime.block_on(async {
        backend("memory", Cache::memory(10_000)).await?;
        #[cfg(feature = "redis")]
        if let Ok(url) = std::env::var("AX1S_REDIS") {
            backend("redis", Cache::redis(&url).await?).await?;
            backend("redis, near", Cache::redis(&url).await?.near(10_000, "5s")).await?;
        }
        #[cfg(feature = "db")]
        for (name, variable) in [("postgres", "AX1S_POSTGRES"), ("mysql", "AX1S_MYSQL")] {
            if let Ok(url) = std::env::var(variable) {
                backend(name, Cache::db(&ax1s_db::Db::connect(url).await?).await?).await?;
            }
        }
        #[cfg(feature = "sqlite")]
        {
            let path = std::env::temp_dir().join(format!("ax1s-cache-{}.db", Id::new()));
            let db = ax1s_db::Db::connect(format!("sqlite:{}", path.display())).await?;
            let done = backend("sqlite, a file", Cache::db(&db).await?).await;
            for end in ["", "-wal", "-shm"] {
                let _ = std::fs::remove_file(format!("{}{end}", path.display()));
            }
            done?;
        }
        Ok(())
    })
}

/// Runs `work` with random numbers on some threads, and gives how often it ran in a second.
fn threads_for(threads: usize, work: impl Fn(u64) + Sync) -> f64 {
    let start = Barrier::new(threads);
    let rate = |seed: u64| {
        let mut random = seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1;
        start.wait();
        let (begin, mut count) = (Instant::now(), 0u64);
        while begin.elapsed() < TIME {
            for _ in 0..1_000 {
                random ^= random << 13;
                random ^= random >> 7;
                random ^= random << 17;
                work(random);
            }
            count += 1_000;
        }
        count as f64 / begin.elapsed().as_secs_f64()
    };
    std::thread::scope(|scope| {
        let running: Vec<_> = (0..threads as u64)
            .map(|seed| {
                let rate = &rate;
                scope.spawn(move || rate(seed + 1))
            })
            .collect();
        running.into_iter().filter_map(|thread| thread.join().ok()).sum()
    })
}

async fn backend(name: &str, cache: Cache) -> Result {
    let cache = cache.prefix(format!("speed:{}:", Id::new())).ttl("5m");
    let value = serde_json::json!({ "id": 42, "name": "Ada Lovelace", "admin": false });
    let value = Arc::new(value);
    let set = tasks(&cache, {
        let value = value.clone();
        move |cache, key| {
            let value = value.clone();
            async move { cache.set(key, &*value).await }
        }
    });
    show(&format!("{name}, set"), set.await?);
    let get = tasks(&cache, |cache, key| async move {
        cache.get::<serde_json::Value>(key).await.map(|value| drop(black_box(value)))
    });
    show(&format!("{name}, get"), get.await?);
    cache.clear().await
}

async fn tasks<F, W>(cache: &Cache, work: W) -> Result<f64>
where
    F: Future<Output = Result> + Send + 'static,
    W: Fn(Cache, String) -> F + Clone + Send + 'static,
{
    let start = Instant::now();
    let mut tasks = tokio::task::JoinSet::new();
    for task in 0..64 {
        let (cache, work) = (cache.clone(), work.clone());
        tasks.spawn(async move {
            let mut count = 0u64;
            while start.elapsed() < TIME {
                work(cache.clone(), format!("{}", (task * 31 + count) % 1_000)).await?;
                count += 1;
            }
            Ok::<_, ax1s_core::Error>(count)
        });
    }
    let counts = tasks.join_all().await.into_iter().sum::<Result<u64, _>>()?;
    Ok(counts as f64 / start.elapsed().as_secs_f64())
}

fn show(what: &str, rate: f64) {
    let rate = if rate >= 1e6 {
        format!("{:.1} million/s", rate / 1e6)
    } else if rate >= 1e4 {
        format!("{:.0} thousand/s", rate / 1e3)
    } else {
        format!("{rate:.0}/s")
    };
    println!("  {what:<52} {rate:>16}");
}
