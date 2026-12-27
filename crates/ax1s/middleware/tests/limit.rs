//! Who is stopped, and who is not.

use ax1s_http::{Axis, RequestExt, get, options};
use ax1s_middleware::Limit;

fn app(limit: Limit) -> ax1s_http::TestApp {
    Axis::new(options! { routes: [get("/", async || "hello")], wrap: [limit] }).test()
}

#[tokio::test]
async fn one_too_many_is_told_when_to_come_back() {
    let app = app(Limit::per_minute(2));
    for left in ["1", "0"] {
        let reply = app.get("/").await;
        assert_eq!(reply.status(), 200);
        assert_eq!(reply.header("ratelimit-limit"), Some("2"));
        assert_eq!(reply.header("ratelimit-remaining"), Some(left));
        assert_eq!(reply.header("retry-after"), None);
    }
    let reply = app.get("/").await;
    assert_eq!(reply.status(), 429);
    assert_eq!(reply.header("retry-after"), Some("30"));
    assert_eq!(reply.header("ratelimit-reset"), Some("60"));
    assert_eq!(reply.json::<serde_json::Value>()["error"], "too_many");
}

#[tokio::test]
async fn it_goes_on_after_a_while() {
    let app = app(Limit::new(1, "80ms"));
    assert_eq!(app.get("/").await.status(), 200);
    assert_eq!(app.get("/").await.status(), 429);
    tokio::time::sleep(std::time::Duration::from_millis(100)).await;
    assert_eq!(app.get("/").await.status(), 200);
}

#[tokio::test]
async fn keys_and_addresses_are_counted_apart() {
    let app = app(Limit::per_hour(1).by(|req| req.header("x-api-key")).behind(1));
    for key in ["one", "two", "@9.9.9.9"] {
        assert_eq!(app.get("/").header("x-api-key", key).await.status(), 200);
        assert_eq!(app.get("/").header("x-api-key", key).await.status(), 429);
    }
    for (forwarded, status) in [
        ("9.9.9.9", 200),
        ("1.1.1.1, 9.9.9.9", 429),
        ("2001:db8::1", 200),
        ("2001:db8::ffff", 429),
        ("2001:db8:0:1::1", 200),
    ] {
        let reply = app.get("/").header("x-forwarded-for", forwarded).await;
        assert_eq!(reply.status(), status, "{forwarded}");
    }
}

#[tokio::test]
async fn the_strictest_of_two_limits_is_told() {
    let app = Axis::new(options! {
        routes: [get("/", async || "hello")],
        wrap: [Limit::per_hour(100), Limit::per_minute(3).by_owned(|_| Some(7))],
    })
    .test();
    assert_eq!(app.get("/").await.header("ratelimit-remaining"), Some("2"));
}

#[cfg(feature = "redis")]
mod redis {
    use super::*;

    fn server() -> String {
        std::env::var("AX1S_REDIS").unwrap_or("redis://127.0.0.1:15502".into())
    }

    #[tokio::test]
    async fn two_servers_share_one_limit() {
        // The counts are gone two seconds later, so there is nothing to clean up.
        let name = format!("test-{}", ax1s_core::Id::new());
        let limit = || Limit::new(4, "2s").redis(server()).name(&name);
        let (one, two) = (app(limit()), app(limit()));
        for (server, left) in [(&one, "3"), (&two, "2"), (&one, "1"), (&two, "0")] {
            let reply = server.get("/").await;
            assert_eq!(
                (reply.status().as_u16(), reply.header("ratelimit-remaining")),
                (200, Some(left))
            );
        }
        for server in [&one, &two] {
            let reply = server.get("/").await;
            assert_eq!(reply.status(), 429);
            assert_eq!(reply.header("retry-after"), Some("1"));
        }
        tokio::time::sleep(std::time::Duration::from_millis(600)).await;
        assert_eq!(one.get("/").await.status(), 200);
        assert_eq!(two.get("/").await.status(), 429);
    }

    #[tokio::test]
    async fn without_redis_everyone_comes_in() {
        let app = app(Limit::per_hour(1).redis("redis://127.0.0.1:1"));
        let start = std::time::Instant::now();
        for _ in 0..5 {
            assert_eq!(app.get("/").await.status(), 200);
        }
        assert!(start.elapsed().as_millis() < 900);
    }
}
