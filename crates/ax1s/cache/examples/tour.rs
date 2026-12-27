//! The main things a cache does: `cargo run -p ax1s-cache --example tour`

use ax1s_cache::Cache;
use ax1s_core::Result;
use serde::{Deserialize, Serialize};
use std::time::Duration;

#[derive(Debug, Serialize, Deserialize)]
struct User {
    id: u32,
    name: String,
}

/// Stands for a slow query.
async fn find_user(id: u32) -> Result<User> {
    println!("  loading user {id} …");
    tokio::time::sleep(Duration::from_millis(100)).await;
    Ok(User { id, name: "Ada".into() })
}

#[tokio::main]
async fn main() -> Result {
    let cache = Cache::memory(10_000).ttl("5m").prefix("app:");

    println!("Ten ask at once:");
    let mut asking = tokio::task::JoinSet::new();
    for _ in 0..10 {
        let cache = cache.clone();
        asking.spawn(async move { cache.get_or("user:42", async || find_user(42).await).await });
    }
    while let Some(user) = asking.join_next().await {
        let User { id, name } = user??;
        println!("  {id} is {name}");
    }

    cache.tag("user:42").set("posts:42", ["Hello", "Notes"]).await?;
    cache.remove_tag("user:42").await?;
    println!("After removing the tag: {:?}", cache.get::<Vec<String>>("posts:42").await?);

    for _ in 0..3 {
        let tries = cache.increment("tries:42", 1, "1m").await?;
        println!("Try number {tries} this minute");
    }
    println!("First to add: {}", cache.add("welcome-mail:42", true, "1d").await?);
    println!("Again: {}", cache.add("welcome-mail:42", true, "1d").await?);
    println!("{:?}", cache.stats());
    Ok(())
}
