//! The code of the README, so that it goes on working.

use ax1s_cache::{Cache, Memory};
use ax1s_core::Result;
use serde::{Deserialize, Serialize};
use std::sync::Arc;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
struct User {
    name: String,
}

async fn load_user(id: u64) -> Result<Arc<User>> {
    Ok(Arc::new(User { name: format!("user {id}") }))
}

#[tokio::test]
async fn cache() -> Result {
    let user = User { name: "Ada".into() };
    let cache = Cache::memory(10_000).ttl("5m").near(1_000, "5s");
    cache.set("user:42", &user).await?;
    let found: Option<User> = cache.get("user:42").await?;
    assert_eq!(found, Some(user));
    cache.remove("user:42").await?;
    let user = cache.get_or("user:42", async || Ok((*load_user(42).await?).clone())).await?;
    assert_eq!(user.name, "user 42");

    let cache = cache.ttl("5m").prefix("app:").stale("1m");
    let codes = cache.clone().prefix("app:codes:").ttl("30s");
    codes.set("a", 1).await?;
    assert_eq!(cache.get("codes:a").await?, Some(1));

    cache.set_for("code:42", 1234, "30s").await?;
    assert!(cache.add("mail:42", true, "1d").await?);
    assert!(!cache.add("mail:42", true, "1d").await?);
    assert_eq!(cache.increment("tries:42", 1, "1m").await?, 1);
    assert!(cache.contains("code:42").await?);
    cache.set_many([("a", 1), ("b", 2)]).await?;
    assert_eq!(cache.get_many::<i32>(["a", "b"]).await?, [Some(1), Some(2)]);
    cache.remove_many(["a", "b"]).await?;
    cache.tag("user:42").set("posts:42", ["Hello"]).await?;
    cache.remove_tag("user:42").await?;
    assert!(!cache.contains("posts:42").await?);
    cache.clear().await?;
    assert!(cache.stats().hits > 0);
    Ok(())
}

#[tokio::test]
async fn memory() -> Result {
    let users: Memory<u64, Arc<User>> = Memory::new(10_000).ttl("5m");
    users.set(42u64, load_user(42).await?);
    assert!(users.get(&42).is_some());
    users.get_or(&42, async || load_user(42).await).await?;

    let pages = Memory::<String, String>::new(100_000)
        .max_weight("64mb", |url, page| url.len() + page.len());
    pages.set("/", "<h1>Hello</h1>".to_owned());
    assert_eq!(pages.stats().weight, 15);
    Ok(())
}
