//! A link does the one thing it was made for, until it ends.
mod common;
use axum::body::Body;
use common::*;
use serde_json::{Value, json};

#[tokio::test(flavor = "multi_thread")]
async fn signed() {
    let s = server("files_signed").await;
    s.homes().await;
    let (ada, bob, stranger) = (s.person("ada"), s.person("bob"), s.stranger());
    for (who, name) in [
        (&ada, "ada/a.txt"),
        (&ada, "ada/b.txt"),
        (&bob, "bob/b.txt"),
    ] {
        assert_eq!(
            put(
                who,
                &format!("/storage/v1/object/homes/{name}"),
                "text/plain",
                name.to_owned()
            )
            .await
            .status,
            201
        );
    }
    let read = ada
        .post(
            "/storage/v1/sign/homes/ada/a.txt",
            json!({"method": "GET", "expires_in": 60}),
        )
        .await;
    assert_eq!(
        (read.status.as_u16(), &read.json()["method"]),
        (200, &json!("GET")),
        "{}",
        read.json()
    );
    assert!(
        (read.json()["expires_at"].as_i64().unwrap() - chrono::Utc::now().timestamp() - 60).abs()
            < 3
    );
    let link = path(&read.json());
    assert_eq!(stranger.get(&link).await.body, b"ada/a.txt");
    assert_eq!(
        send(&stranger, "HEAD", &link, &[], Body::empty())
            .await
            .status,
        200
    );
    // for another file, another bucket, another method, or changed in any way
    let token = link.split_once("token=").unwrap().1;
    let (grant, signature) = token.split_once('.').unwrap();
    for other in [
        link.replace("a.txt?", "b.txt?"),
        link.replace("ada/a", "bob/b"),
        link.replace("/homes/", "/other/"),
        format!("/storage/v1/signed/homes/ada/a.txt?token={grant}"),
        format!("/storage/v1/signed/homes/ada/a.txt?token=x{grant}.{signature}"),
        "/storage/v1/signed/homes/ada/a.txt".into(),
        format!("/storage/v1/signed/homes/ada/x/..%2Fa.txt?token={token}"),
    ] {
        assert!(
            matches!(stranger.get(&other).await.status.as_u16(), 400 | 403),
            "{other}"
        );
    }
    assert_eq!(
        put(&stranger, &link, "text/plain", "mine now").await.json()["error"],
        "link_invalid"
    );
    assert_eq!(
        stranger
            .post(&link.replace("/signed/", "/complete/"), Value::Null)
            .await
            .json()["error"],
        "link_invalid"
    );
    // nobody signs what they may not do themselves
    assert_eq!(
        bob.post("/storage/v1/sign/homes/ada/a.txt", json!({"method": "GET"}))
            .await
            .status,
        404
    );
    assert_eq!(
        bob.post("/storage/v1/sign/homes/ada/c.txt", json!({"method": "PUT"}))
            .await
            .status,
        403
    );
    assert_eq!(
        ada.post(
            "/storage/v1/sign/homes/ada/a.txt",
            json!({"method": "DELETE"})
        )
        .await
        .status,
        400
    );
    assert_eq!(
        ada.post("/storage/v1/sign/homes/ada/a.txt", json!({"direct": true}))
            .await
            .json()["error"],
        "no_direct_links"
    );
    let short = path(
        &ada.post("/storage/v1/sign/homes/ada/a.txt", json!({"expires_in": 1}))
            .await
            .json(),
    );
    tokio::time::sleep(std::time::Duration::from_millis(1100)).await;
    assert_eq!(stranger.get(&short).await.json()["error"], "link_expired");

    // an upload: of the type and size it says, to that name
    let made = ada
        .post(
            "/storage/v1/sign/homes/ada/new.png",
            json!({"method": "PUT", "content_type": "image/png", "max_bytes": 100}),
        )
        .await
        .json();
    assert!(!made["url"].as_str().unwrap().contains("apikey"));
    let link = path(&made);
    assert_eq!(
        put(&stranger, &link, "image/png", vec![b'x'; 101])
            .await
            .status,
        413
    );
    assert_eq!(
        put(&stranger, &link, "image/png", "<html>").await.status,
        415
    );
    assert_eq!(
        put(&stranger, &link, "text/plain", "text").await.status,
        415
    );
    assert_eq!(
        put(&stranger, &link.replace("new", "a"), "image/png", PNG)
            .await
            .status,
        403
    );
    assert_eq!(stranger.get(&link).await.status, 403);
    assert_eq!(put(&stranger, &link, "image/png", PNG).await.status, 201);
    assert_eq!(
        s.count(
            "SELECT count(*) FROM files.objects WHERE name = 'ada/new.png' AND owner_id = 'ada'"
        )
        .await,
        1
    );
    assert_eq!(
        put(&stranger, &link, "image/png", PNG).await.status,
        201,
        "sending it again is fine"
    );
    // a file someone else put there since is not replaced
    s.bucket(json!({"name": "drop", "policies": {"write": true}}))
        .await;
    let link = path(
        &bob.post("/storage/v1/sign/drop/x", json!({"method": "PUT"}))
            .await
            .json(),
    );
    assert_eq!(
        put(&ada, "/storage/v1/object/drop/x", "text/plain", "ada's")
            .await
            .status,
        201
    );
    assert_eq!(
        put(&stranger, &link, "text/plain", "bob's").await.status,
        403
    );
    assert_eq!(s.http.get("/storage/v1/object/drop/x").await.body, b"ada's");
}

#[tokio::test(flavor = "multi_thread")]
async fn shares() {
    let s = server("files_shares").await;
    s.homes().await;
    assert_eq!(
        put(
            &s.http,
            "/storage/v1/object/homes/r.pdf",
            "application/pdf",
            "%PDF-1.7"
        )
        .await
        .status,
        201
    );
    let manage = "/storage/v1/manage/buckets/homes/shares";
    let share = async |permissions: &str| {
        let made = s.http.post(manage, json!({"key": "r.pdf", "expires_in": 3600, "permissions": permissions, "label": "x"})).await;
        assert_eq!(made.status, 201, "{}", made.json());
        made.json()
    };
    let (view, download, both) = (
        share("view").await,
        share("download").await,
        share("both").await,
    );
    let stranger = s.stranger();
    assert!(header(&stranger.get(&path(&view)).await, "content-disposition").starts_with("inline"));
    assert_eq!(
        stranger
            .get(&format!("{}?download", path(&view)))
            .await
            .status,
        403
    );
    assert!(
        header(&stranger.get(&path(&download)).await, "content-disposition")
            .starts_with("attachment")
    );
    assert!(
        header(
            &stranger.get(&format!("{}?download=1", path(&both))).await,
            "content-disposition"
        )
        .starts_with("attachment")
    );
    let listed = s.http.get(manage).await.json();
    assert_eq!(
        (
            &listed["total"],
            &listed["data"][2]["hits"],
            &listed["data"][2]["url"]
        ),
        (&json!(3), &json!(1), &Value::Null)
    );
    assert_eq!(
        s.count("SELECT count(*) FROM files.shares WHERE hash LIKE 'pbs_%'")
            .await,
        0
    );
    assert_eq!(s.person("ada").get(manage).await.status, 403);
    assert_eq!(
        s.http
            .ask(
                "DELETE",
                &format!("{manage}/{}", view["id"].as_str().unwrap()),
                Value::Null
            )
            .await
            .status,
        204
    );
    assert_eq!(stranger.get(&path(&view)).await.status, 410);
    s.app
        .db()
        .await
        .unwrap()
        .batch_execute("UPDATE files.shares SET expires_at = now() WHERE permissions = 'both'")
        .await
        .unwrap();
    assert_eq!(stranger.get(&path(&both)).await.status, 410);
    assert_eq!(
        s.http
            .ask("DELETE", "/storage/v1/object/homes/r.pdf", Value::Null)
            .await
            .status,
        204
    );
    assert_eq!(stranger.get(&path(&download)).await.status, 404);
    assert_eq!(
        stranger.get("/storage/v1/share/pbs_guess").await.status,
        404
    );
}
