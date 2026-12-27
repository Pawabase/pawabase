//! The same behaviour, whatever is behind the cache.

mod suite;

use ax1s_cache::Cache;
use ax1s_core::Result;

#[cfg(any(feature = "redis", feature = "postgres", feature = "mysql"))]
fn address(name: &str, default: &str) -> String {
    std::env::var(name).unwrap_or_else(|_| default.to_owned())
}

#[tokio::test(flavor = "multi_thread")]
async fn memory() -> Result {
    suite::run_in_time(Cache::memory(10_000), Cache::memory(10_000)).await
}

#[cfg(feature = "redis")]
#[tokio::test(flavor = "multi_thread")]
async fn redis() -> Result {
    let url = address("AX1S_REDIS", "redis://127.0.0.1:15502");
    suite::run_in_time(Cache::redis(&url).await?, Cache::redis(&url).await?).await?;

    let everything = Cache::redis(&url).await?.prefix("");
    assert!(everything.clear().await.is_err(), "this would empty all of Redis");
    Ok(())
}

#[cfg(any(feature = "postgres", feature = "mysql", feature = "sqlite"))]
mod db {
    use super::*;
    use ax1s_db::{Db, Sql, sql};
    use std::time::Duration;

    async fn run(url: &str) -> Result {
        let db = Db::connect(url).await?;
        // The tables are made by whoever comes first, also when many come at once.
        let (cache, other, _) = tokio::try_join!(Cache::db(&db), Cache::db(&db), Cache::db(&db))?;
        suite::run_in_time(cache.clone(), other).await?;
        sweeps(&db, cache).await
    }

    /// What expired is deleted, a few at a time, while others write.
    async fn sweeps(db: &Db, cache: Cache) -> Result {
        let root = format!("sweep{}:", ax1s_core::Id::new());
        let cache = cache.prefix(&root).ttl("1ms");
        cache.tag("t").set_many((0..100).map(|n| (format!("{n}"), n))).await?;
        let mut left = 200;
        for n in 0..1_000 {
            cache.set_for("again", n, "1m").await?;
            if n % 64 == 63 {
                tokio::time::sleep(Duration::from_millis(20)).await;
                let mut count = Sql::raw("select ");
                count +=
                    sql!("(select count(*) from ax1s_cache where substr(name, 1, 32) = {root})");
                count += sql!(
                    "+ (select count(*) from ax1s_cache_tags where substr(name, 1, 32) = {root})"
                );
                left = db.value(count).await?;
                if left == 1 {
                    break;
                }
            }
        }
        assert_eq!(left, 1, "only the one that is still good");
        cache.clear().await
    }

    #[cfg(feature = "sqlite")]
    #[tokio::test(flavor = "multi_thread")]
    async fn sqlite() -> Result {
        run("sqlite::memory:").await?;
        let path = std::env::temp_dir().join(format!("ax1s-cache-{}.db", ax1s_core::Id::new()));
        let done = run(&format!("sqlite:{}", path.display())).await;
        for end in ["", "-wal", "-shm"] {
            let _ = std::fs::remove_file(format!("{}{end}", path.display()));
        }
        done
    }

    #[cfg(feature = "postgres")]
    #[tokio::test(flavor = "multi_thread")]
    async fn postgres() -> Result {
        run(&address("AX1S_POSTGRES", "postgres://postgres@127.0.0.1:15501/ax1s")).await
    }

    #[cfg(feature = "mysql")]
    #[tokio::test(flavor = "multi_thread")]
    async fn mysql() -> Result {
        run(&address("AX1S_MYSQL", "mysql://root@127.0.0.1:15503/ax1s")).await
    }
}
