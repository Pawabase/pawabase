//! Asks real services: `cargo test -p ax1s-auth --features oauth --test live -- --ignored`
#![cfg(feature = "oauth")]

use ax1s_auth::{Breaches, OAuth, Provider, Store};
use ax1s_core::Result;

#[tokio::test]
#[ignore = "needs the internet"]
async fn leaked_passwords() -> Result {
    let breaches = Breaches::new()?;
    assert!(breaches.count("password123").await? > 1000);
    assert_eq!(breaches.check("password123").await.unwrap_err().code_str(), "leaked_password");
    Ok(())
}

/// They all are where we think, and say so themselves.
#[tokio::test]
#[ignore = "needs the internet"]
async fn services() -> Result {
    let providers = [
        Provider::google("id", "s"),
        Provider::gitlab("id", "s"),
        Provider::linkedin("id", "s"),
        Provider::slack("id", "s"),
        Provider::microsoft("id", "s", "common"),
        Provider::github("id", "s"),
    ];
    let oauth = OAuth::new(&Store::memory(), "https://example.com/callback", providers)?;
    for name in oauth.names() {
        let away = oauth.begin(name, "/").await?;
        assert!(away.url.starts_with("https://"), "{}", away.url);
    }
    Ok(())
}
