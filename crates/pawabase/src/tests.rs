//! The whole program as a request sees it: every part installed, on a database of its own.

use axum::http::Method;
use kernel::testing::{Client, PUBLISHABLE, SECRET, app};
use serde_json::{Value, json};

macro_rules! ok {
    ($a:expr, $s:expr) => {{
        let a = $a;
        assert_eq!(
            a.status.as_u16(),
            $s,
            "{}",
            String::from_utf8_lossy(&a.body)
        );
        a.json()
    }};
}

#[tokio::test(flavor = "multi_thread")]
async fn keys_settings_and_the_log() {
    let app = app("control", crate::assembly::MIGRATIONS).await;
    let log = crate::request_log::Log::start(&app);
    let router = crate::assembly::parts(&app)
        .await
        .unwrap()
        .fallback(crate::http::nothing);
    let admin = Client::new(&app, router, SECRET);
    let app_key = admin.with(PUBLISHABLE, None);
    ok!(admin.with("", None).get("/healthz").await, 200);
    for path in ["overview", "logs", "keys", "audit", "events", "settings"] {
        ok!(admin.get(&format!("/control/v1/{path}")).await, 200);
        ok!(app_key.get(&format!("/control/v1/{path}")).await, 403);
        ok!(
            admin
                .with("", None)
                .get(&format!("/control/v1/{path}"))
                .await,
            401
        );
    }
    // a key works at once, and stops at once
    let made = ok!(
        admin
            .post(
                "/control/v1/keys",
                json!({"name": "server", "kind": "secret"})
            )
            .await,
        201
    );
    let key = made["key"].as_str().unwrap();
    assert!(
        !made["shown"].as_str().unwrap().contains(key)
            && !ok!(admin.get("/control/v1/keys").await, 200)
                .to_string()
                .contains(key)
    );
    ok!(admin.with(key, None).get("/control/v1/keys").await, 200);
    ok!(
        admin
            .ask(
                Method::DELETE.as_str(),
                &format!("/control/v1/keys/{}", made["id"].as_str().unwrap()),
                Value::Null
            )
            .await,
        204
    );
    ok!(admin.with(key, None).get("/control/v1/keys").await, 401);
    ok!(
        admin
            .ask(
                "PATCH",
                "/control/v1/settings",
                json!({"name": "Shop", "allowed_origins": ["https://shop.example/"]})
            )
            .await,
        200
    );
    assert_eq!(
        ok!(admin.get("/control/v1/settings").await, 200)["allowed_origins"],
        json!(["https://shop.example"])
    );
    for bad in [
        "shop.example",
        "https://shop.example/page",
        "javascript:alert(1)",
    ] {
        ok!(
            admin
                .ask(
                    "PATCH",
                    "/control/v1/settings",
                    json!({"allowed_origins": [bad]})
                )
                .await,
            400
        );
    }
    let audits = ok!(admin.get("/control/v1/audit?action=key.").await, 200);
    assert_eq!(
        (
            audits["total"].as_i64(),
            audits["data"][0]["action"].as_str()
        ),
        (Some(2), Some("key.revoked"))
    );
    for n in 0..3 {
        log.write(crate::request_log::Line {
            at: chrono::Utc::now(),
            id: format!("r{n}"),
            service: "data",
            method: "GET".into(),
            path: "/rest/v1/x".into(),
            status: 200 + n * 150,
            us: 4000,
            ip: "203.0.113.7".into(),
            actor: None,
            user: None,
            agent: None,
            error: None,
            key: None,
            role: "anon",
            country: None,
            bytes_in: 0,
            bytes_out: 0,
            spans: vec![],
        });
    }
    log.finish(&app).await;
    let first = ok!(admin.get("/control/v1/logs?limit=2").await, 200);
    assert_eq!(
        (
            first["data"][0]["request"].as_str(),
            first["data"].as_array().unwrap().len()
        ),
        (Some("r2"), 2)
    );
    assert_eq!(
        ok!(
            admin
                .get(&format!(
                    "/control/v1/logs?limit=2&before={}",
                    first["next"].as_str().unwrap()
                ))
                .await,
            200
        )["data"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    assert_eq!(
        ok!(admin.get("/control/v1/logs?status=5xx").await, 200)["data"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    let last = ok!(admin.get("/control/v1/overview").await, 200)["requests"]
        .as_array()
        .unwrap()
        .iter()
        .map(|m| m["count"].as_i64().unwrap())
        .sum::<i64>();
    assert_eq!(last, 3);
}

/// Pages people's files and functions make are kept apart from Studio; sign-in's own pages must still be able to send their form.
#[tokio::test(flavor = "multi_thread")]
async fn only_other_peoples_pages_are_kept_apart() {
    use axum::{Router, response::Html, routing::get};
    use tower::ServiceExt;
    let app = app("edge", crate::assembly::MIGRATIONS).await;
    let log = crate::request_log::Log::start(&app);
    let page = || async { Html("<p>hi") };
    let router = crate::http::around(
        &app,
        &log,
        Router::new()
            .route("/auth/v1/authorize/google", get(page))
            .route("/functions/v1/page", get(page)),
    )
    .await
    .unwrap();
    for (path, apart) in [
        ("/auth/v1/authorize/google", false),
        ("/functions/v1/page", true),
    ] {
        let answer = router
            .clone()
            .oneshot(
                axum::http::Request::get(path)
                    .body(axum::body::Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        let rules: Vec<_> = answer
            .headers()
            .get_all("content-security-policy")
            .iter()
            .filter_map(|v| v.to_str().ok())
            .collect();
        assert_eq!(rules.iter().any(|r| r.contains("sandbox")), apart, "{path}");
    }
}

#[tokio::test]
async fn studio_opens_at_every_address_of_its_own() {
    use tower::ServiceExt;
    let built = std::env::temp_dir().join(format!("studio-{}", kernel::id()));
    std::fs::create_dir_all(built.join("assets")).unwrap();
    std::fs::write(built.join("_shell.html"), "<!doctype html>studio").unwrap();
    std::fs::write(built.join("assets/a.js"), "1").unwrap();
    let router = crate::http::pages::around(axum::Router::new(), &built);
    for (path, cache) in [
        ("/", "no-cache"),
        ("/auth", "no-cache"),
        ("/tables/notes", "no-cache"),
        ("/assets/a.js", "public, max-age=31536000, immutable"),
    ] {
        let answer = router
            .clone()
            .oneshot(
                axum::http::Request::get(path)
                    .body(axum::body::Body::empty())
                    .unwrap(),
            )
            .await
            .unwrap();
        assert_eq!(
            (
                answer.status().as_u16(),
                answer.headers()["cache-control"].to_str().unwrap()
            ),
            (200, cache),
            "{path}"
        );
        assert!(
            answer.headers().contains_key("content-security-policy"),
            "{path}"
        );
    }
    // a wrong address of the API is not a page
    let wrong = router
        .oneshot(
            axum::http::Request::get("/rest/v1/nothing")
                .body(axum::body::Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(wrong.status(), 404);
    std::fs::remove_dir_all(built).unwrap();
}
