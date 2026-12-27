//! How long things take: `cargo run --release -p ax1s-auth --example speed --features redis`

use ax1s_auth::*;
use ax1s_core::Result;
use std::{hint::black_box, time::Instant};

async fn time<T>(name: &str, count: u32, mut work: impl AsyncFnMut() -> Result<T>) -> Result {
    let start = Instant::now();
    for _ in 0..count {
        black_box(work().await?);
    }
    let each = start.elapsed() / count;
    println!("{name:<34}{each:>12.1?}{:>14.0} a second", 1.0 / each.as_secs_f64());
    Ok(())
}

async fn sessions(name: &str, store: &Store, count: u32) -> Result {
    let sessions = Sessions::new(store);
    let (_, token) = sessions.start(Session::of(1)).await?;
    time(name, count, async || sessions.find(token.show()).await).await
}

#[tokio::main]
async fn main() -> Result {
    sessions("a session, in memory", &Store::memory(), 200_000).await?;
    #[cfg(feature = "redis")]
    if let Ok(url) = std::env::var("AX1S_REDIS") {
        sessions("a session, in Redis", &Store::redis(&url).await?, 5_000).await?;
    }
    for (name, key) in [
        ("a token, HS256", SigningKey::shared("0123456789012345678901234567890123")?),
        ("a token, EdDSA", SigningKey::ed25519()),
        ("a token, ES256", SigningKey::p256()),
    ] {
        let tokens = Tokens::new("https://example.com", key);
        let made = tokens.make(Claims::of(1), "1h")?;
        time(name, 20_000, async || tokens.check(made.show())).await?;
    }
    let passwords = Passwords::new();
    time("a password", 30, async || passwords.hash("lamp river seven").await).await
}
