//! What a browser hears about other sites.

use ax1s_http::{App, Method, Status};
use ax1s_middleware::{Cors, Limit};

fn app(cors: Cors) -> ax1s_http::TestApp {
    App::new()
        .wrap(cors)
        .wrap(Limit::per_hour(2))
        .get("/", async || ([("vary", "accept")], "hello"))
        .test()
}

#[tokio::test]
async fn only_the_sites_you_named() {
    let app = app(Cors::new()
        .origin("https://a.com")
        .credentials()
        .expose(["x-total"]));

    let reply = app.get("/").header("origin", "https://a.com").await;
    assert_eq!(
        reply.header("access-control-allow-origin"),
        Some("https://a.com")
    );
    assert_eq!(
        reply.header("access-control-allow-credentials"),
        Some("true")
    );
    assert_eq!(
        reply.header("access-control-expose-headers"),
        Some("x-total")
    );
    let vary: Vec<_> = reply.headers().get_all("vary").iter().collect();
    assert_eq!(vary, ["accept", "origin"]);

    let reply = app
        .get("/")
        .header("origin", "https://a.com.evil.com")
        .await;
    assert_eq!(reply.header("access-control-allow-origin"), None);
    assert_eq!(reply.header("access-control-allow-credentials"), None);

    // An answer of a middleware further in can be read too.
    let reply = app.get("/").header("origin", "https://a.com").await;
    assert_eq!(reply.status(), 429);
    assert_eq!(
        reply.header("access-control-allow-origin"),
        Some("https://a.com")
    );
}

#[tokio::test]
async fn preflights_are_answered_here() {
    let cors = Cors::new()
        .allow(|origin| origin.ends_with(".a.com"))
        .max_age("10m");
    let app = app(cors.clone().methods([Method::GET, Method::PUT]));
    let ask = |origin: &'static str| {
        app.request(Method::OPTIONS, "/")
            .header("origin", origin)
            .header("access-control-request-method", "PUT")
            .header("access-control-request-headers", "x-one,x-two")
    };
    let reply = ask("https://b.a.com").await;
    assert_eq!(reply.status(), Status::NO_CONTENT);
    assert_eq!(
        reply.header("access-control-allow-origin"),
        Some("https://b.a.com")
    );
    assert_eq!(
        reply.header("access-control-allow-methods"),
        Some("GET, PUT")
    );
    assert_eq!(
        reply.header("access-control-allow-headers"),
        Some("x-one,x-two")
    );
    assert_eq!(reply.header("access-control-max-age"), Some("600"));

    let reply = ask("https://evil.com").await;
    assert_eq!(reply.header("access-control-allow-methods"), None);
    assert_eq!(reply.header("vary"), Some("origin"));
}

#[tokio::test]
async fn everyone_gets_one_answer_for_all() {
    let reply = app(Cors::new().any())
        .get("/")
        .header("origin", "https://x.com")
        .await;
    assert_eq!(reply.header("access-control-allow-origin"), Some("*"));
    assert_eq!(reply.header("vary"), Some("accept"));
}

#[test]
#[should_panic(expected = "do not go together")]
fn everyone_with_cookies_is_refused() {
    let _ = Cors::new().credentials().origin("*");
}

#[test]
#[should_panic(expected = "is not an origin")]
fn an_origin_has_no_slash_at_the_end() {
    let _ = Cors::new().origin("https://example.com/");
}
