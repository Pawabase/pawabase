//! The same behaviour, wherever things are kept.

use ax1s_auth::{
    Codes, Key, Proof, Refresh, Session, Sessions, SigningKey, Store, Throttle, Tokens,
};
use ax1s_core::{Id, Result};
use std::time::Duration;
use tokio::{task::JoinSet, time::sleep};

async fn suite(store: Store, other: Store) -> Result {
    let ada = format!("Ada-{}", Id::new());
    let sessions = Sessions::new(&store);

    // Both servers see the same, and names are told apart by every letter.
    let (one, token) = sessions.start(Session::of(&ada)).await?;
    let (two, second) = Sessions::new(&other).start(Session::of(&ada)).await?;
    sessions.start(Session::of(ada.to_lowercase())).await?;
    assert_eq!(Sessions::new(&other).find(token.show()).await?.unwrap().user, ada);
    assert_eq!(sessions.list(&ada).await?.len(), 2);

    // Changes at the same time are all kept.
    let mut all = JoinSet::new();
    for i in 0..8 {
        let (sessions, id) = (sessions.clone(), one.id.clone());
        all.spawn(async move {
            let add = |session: &mut Session| {
                session.data.insert(format!("n{i}"), "é\"'\\".into());
            };
            sessions.change(&id, add).await
        });
    }
    while let Some(done) = all.join_next().await {
        done??;
    }
    let found = sessions.find(token.show()).await?.unwrap();
    assert_eq!(found.data.len(), 8);
    assert_eq!(found.get::<String>("n3").as_deref(), Some("é\"'\\"));

    // A new token ends the old one.
    let shown = |session: &mut Session| session.proofs.push((Proof::App, 1));
    let (_, renewed) = sessions.renew(&one.id, shown).await?;
    assert!(sessions.find(token.show()).await?.is_none());
    assert_eq!(sessions.find(renewed.show()).await?.unwrap().proofs.len(), 1);

    sessions.allow(&ada, ["posts:*"]).await?;
    assert!(sessions.find(second.show()).await?.unwrap().grants.allow("posts:read"));

    // Nobody ends the session of someone else.
    assert!(!sessions.end("bob", &one.id).await?);
    assert_eq!(sessions.end_all(&ada, Some(&two.id)).await?, 1);
    assert!(sessions.find(renewed.show()).await?.is_none());
    assert!(sessions.find(second.show()).await?.is_some());
    assert!(sessions.end(&ada, &two.id).await?);
    assert!(sessions.list(&ada).await?.is_empty());

    // Over is over.
    let short = Sessions::new(&store).idle("150ms");
    let (_, token) = short.start(Session::of(&ada)).await?;
    for _ in 0..3 {
        sleep(Duration::from_millis(60)).await;
        assert!(short.find(token.show()).await?.is_some(), "it is in use");
    }
    sleep(Duration::from_millis(250)).await;
    assert!(short.find(token.show()).await?.is_none());
    assert!(short.list(&ada).await?.is_empty());

    // Of many with the right code, one is let in.
    let codes = Codes::new(&store, &Key::random());
    let code = codes.make("sign-in", &ada).await?;
    let mut all = JoinSet::new();
    for _ in 0..4 {
        let (codes, ada, code) = (codes.clone(), ada.clone(), code.clone());
        all.spawn(async move { codes.check("sign-in", &ada, code.show()).await.is_ok() });
    }
    assert_eq!(all.join_all().await.into_iter().filter(|ok| *ok).count(), 1);

    // Counting, by many at once.
    let throttle = Throttle::new(&store, "test", 10, "400ms");
    let mut all = JoinSet::new();
    for _ in 0..25 {
        let (throttle, ada) = (throttle.clone(), ada.clone());
        all.spawn(async move { throttle.hit(&ada).await.is_ok() });
    }
    let passed = all.join_all().await.into_iter().filter(|ok| *ok).count();
    assert_eq!(passed, 10);
    assert_eq!(throttle.hit(&ada).await.unwrap_err().code_str(), "too_many_tries");
    sleep(Duration::from_millis(500)).await;
    throttle.hit(&ada).await?;

    // Of two who refresh at once, one gets a pair, and nobody is thrown out.
    let tokens = Tokens::new("test", SigningKey::ed25519());
    let refresh = Refresh::new(&store, &Key::random(), &tokens);
    let pair = refresh.start(&ada, ["a"]).await?;
    let text = pair.refresh_token.show();
    let (a, b) = tokio::join!(refresh.next(text), refresh.next(text));
    let (good, bad) = if a.is_ok() { (a, b) } else { (b, a) };
    assert_eq!(bad.unwrap_err().code_str(), "just_used");
    let next = refresh.next(good?.refresh_token.show()).await?;
    // Two turns later, it was stolen.
    assert_eq!(refresh.next(text).await.unwrap_err().code_str(), "stolen_token");
    assert_eq!(refresh.next(next.refresh_token.show()).await.unwrap_err().status(), 401);
    refresh.start(&ada, ["a"]).await?;
    assert_eq!(refresh.end_all(&ada).await?, 1);
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn memory() -> Result {
    let store = Store::memory();
    suite(store.clone(), store).await
}

#[cfg(any(feature = "redis", feature = "postgres", feature = "mysql"))]
fn address(name: &str, default: &str) -> String {
    std::env::var(name).unwrap_or_else(|_| default.to_owned())
}

#[cfg(feature = "redis")]
#[tokio::test(flavor = "multi_thread")]
async fn redis() -> Result {
    let url = address("AX1S_REDIS", "redis://127.0.0.1:15502");
    suite(Store::redis(&url).await?, Store::redis(&url).await?).await
}

#[cfg(feature = "db")]
#[allow(dead_code)]
async fn db(url: &str) -> Result {
    let (one, two) = (ax1s_db::Db::connect(url).await?, ax1s_db::Db::connect(url).await?);
    let (one, two) = tokio::try_join!(Store::db(&one), Store::db(&two))?;
    suite(one, two).await
}

#[cfg(feature = "postgres")]
#[tokio::test(flavor = "multi_thread")]
async fn postgres() -> Result {
    db(&address("AX1S_POSTGRES", "postgres://postgres@127.0.0.1:15501/ax1s")).await
}

#[cfg(feature = "mysql")]
#[tokio::test(flavor = "multi_thread")]
async fn mysql() -> Result {
    db(&address("AX1S_MYSQL", "mysql://root@127.0.0.1:15503/ax1s")).await
}

#[cfg(feature = "sqlite")]
#[tokio::test(flavor = "multi_thread")]
async fn sqlite() -> Result {
    let path = std::env::temp_dir().join(format!("ax1s-auth-{}.db", Id::new()));
    let done = db(&format!("sqlite://{}", path.display())).await;
    for end in ["", "-wal", "-shm"] {
        let _ = std::fs::remove_file(format!("{}{end}", path.display()));
    }
    done
}
