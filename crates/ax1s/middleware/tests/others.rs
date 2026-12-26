//! Ids, headers, time and passwords.

use ax1s_core::Id;
use ax1s_http::App;
use ax1s_middleware::{Basic, Bearer, Log, ReqId, RequestId, Secure, Timeout};
use std::{
    io::Write,
    sync::{Arc, Mutex},
    time::Duration,
};

#[tokio::test]
async fn an_id_is_kept_or_made() {
    let app = App::new()
        .wrap(RequestId::new())
        .get("/", async |id: ReqId| id.to_string())
        .test();
    let reply = app.get("/").header("x-request-id", "abc-1").await;
    assert_eq!(
        (reply.header("x-request-id"), reply.text().as_str()),
        (Some("abc-1"), "abc-1")
    );

    for bad in ["", "a b", "<script>", &"x".repeat(129)] {
        let reply = app.get("/").header("x-request-id", bad).await;
        let id = reply.header("x-request-id").unwrap();
        assert!(id.parse::<Id>().is_ok(), "{id}");
        assert_eq!(reply.text(), id);
    }
}

#[tokio::test]
async fn what_the_handler_says_wins() {
    let app = App::new()
        .wrap(Secure::new().hsts("1d").without("Referrer-Policy"))
        .get("/", async || ([("x-frame-options", "SAMEORIGIN")], "hello"))
        .test();
    let reply = app.get("/").await;
    assert_eq!(reply.header("x-content-type-options"), Some("nosniff"));
    assert_eq!(reply.header("x-frame-options"), Some("SAMEORIGIN"));
    assert_eq!(
        reply.header("strict-transport-security"),
        Some("max-age=86400")
    );
    assert_eq!(reply.header("referrer-policy"), None);
    assert_eq!(
        app.get("/nowhere").await.header("x-frame-options"),
        Some("DENY")
    );
}

#[tokio::test]
async fn slow_work_is_dropped() {
    struct Dropped(Arc<Mutex<bool>>);
    impl Drop for Dropped {
        fn drop(&mut self) {
            *self.0.lock().unwrap() = true;
        }
    }
    let dropped = Arc::new(Mutex::new(false));
    let seen = dropped.clone();
    let app = App::new()
        .wrap(Timeout::new("20ms"))
        .get("/", move || {
            let guard = Dropped(seen.clone());
            async move {
                let _guard = guard;
                tokio::time::sleep(Duration::from_secs(60)).await;
                "late"
            }
        })
        .test();
    assert_eq!(app.get("/").await.status(), 504);
    assert!(*dropped.lock().unwrap());
}

#[tokio::test]
async fn only_the_right_password() {
    let app = App::new()
        .wrap(Basic::new("ada", "open:sesame"))
        .get("/", async || "in")
        .test();
    // ada:open:sesame
    let right = "Basic YWRhOm9wZW46c2VzYW1l";
    assert_eq!(
        app.get("/").header("authorization", right).await.status(),
        200
    );
    for wrong in [
        "Basic YWRhOm9wZW4=",
        "Basic ",
        "Basic",
        "Bearer YWRhOm9wZW46c2VzYW1l",
    ] {
        let reply = app.get("/").header("authorization", wrong).await;
        assert_eq!(reply.status(), 401, "{wrong}");
        assert!(
            reply
                .header("www-authenticate")
                .unwrap()
                .starts_with("Basic realm")
        );
    }
    let app = App::new()
        .wrap(Bearer::new("token"))
        .get("/", async || "in")
        .test();
    assert_eq!(
        app.get("/")
            .header("authorization", "bearer token")
            .await
            .status(),
        200
    );
    assert_eq!(
        app.get("/")
            .header("authorization", "Bearer toke")
            .await
            .status(),
        401
    );
    assert_eq!(app.get("/").await.status(), 401);
}

#[derive(Clone, Default)]
struct Lines(Arc<Mutex<Vec<u8>>>);

impl Write for Lines {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        self.0.lock().unwrap().write(bytes)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

#[tokio::test]
async fn every_request_is_a_line() {
    let lines = Lines::default();
    let writer = lines.clone();
    let subscriber = tracing_subscriber::fmt()
        .with_writer(move || writer.clone())
        .with_ansi(false)
        .with_max_level(tracing::Level::DEBUG)
        .finish();
    let _guard = tracing::subscriber::set_default(subscriber);

    let app = App::new()
        .wrap(RequestId::new())
        .wrap(Log::new().skip("/health"))
        .get("/users/{id}", async || {
            tracing::info!("inside");
            "hello"
        })
        .get("/health", async || "fine")
        .get(
            "/broken",
            async || if true { panic!("on purpose") } else { "" },
        )
        .test();
    app.get("/users/7?token=secret")
        .header("x-request-id", "abc")
        .await;
    app.get("/nowhere").await;
    app.get("/health").await;
    assert_eq!(app.get("/broken").await.status(), 500);

    let text = String::from_utf8(lines.0.lock().unwrap().clone()).unwrap();
    let mine: Vec<&str> = text
        .lines()
        .filter(|line| line.contains("ax1s_middleware"))
        .collect();
    assert_eq!(mine.len(), 3, "{text}");
    for part in [
        "INFO",
        "GET",
        "/users/7",
        "/users/{id}",
        "status=200",
        "ms=",
        "abc",
    ] {
        assert!(mine[0].contains(part), "{part} is not in {}", mine[0]);
    }
    assert!(
        mine[1].contains("WARN") && mine[1].contains("status=404"),
        "{}",
        mine[1]
    );
    assert!(
        mine[2].contains("ERROR") && mine[2].contains("status=500"),
        "{}",
        mine[2]
    );
    let inside = text.lines().find(|line| line.contains("inside")).unwrap();
    assert!(inside.contains("id=abc"), "{inside}");
    assert!(!text.contains("secret"), "{text}");
}
