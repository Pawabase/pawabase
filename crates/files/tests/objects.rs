//! Files come in whole or not at all, go out in parts, and are only for those a policy lets.
mod common;
use axum::body::Body;
use bytes::Bytes;
use common::*;
use futures::StreamExt;
use kernel::testing::SECRET;
use serde_json::{Value, json};
use std::{
    sync::{
        Arc,
        atomic::{AtomicUsize, Ordering},
    },
    time::Duration,
};

#[tokio::test(flavor = "multi_thread")]
async fn there_and_back() {
    let s = server("files_there").await;
    s.bucket(json!({"name": "media", "public": true, "types": ["image/*", "text/plain"], "max_size": 1000, "cache_seconds": 60})).await;
    let made = put(
        &s.http,
        "/storage/v1/object/media/logos/a%20b.png",
        "image/png",
        PNG,
    )
    .await;
    assert_eq!(made.status, 201, "{}", made.json());
    let made = made.json();
    assert_eq!(
        (
            &made["key"],
            &made["size"],
            &made["content_type"],
            &made["url"]
        ),
        (
            &json!("logos/a b.png"),
            &json!(PNG.len()),
            &json!("image/png"),
            &json!("http://localhost:8000/storage/v1/files/media/logos/a%20b.png")
        )
    );

    let stranger = s.stranger();
    for path in [
        "/storage/v1/files/media/logos/a%20b.png",
        "/storage/v1/object/media/logos/a%20b.png?apikey=pb_pk_test",
    ] {
        let got = stranger.get(path).await;
        assert_eq!((got.status.as_u16(), got.body.as_slice()), (200, PNG));
        assert_eq!(
            (
                header(&got, "content-type"),
                header(&got, "x-content-type-options"),
                header(&got, "cache-control"),
                header(&got, "content-disposition")
            ),
            (
                "image/png",
                "nosniff",
                "public, max-age=60",
                "inline; filename=\"a b.png\""
            )
        );
    }
    let path = "/storage/v1/files/media/logos/a%20b.png";
    let etag = format!("\"{}\"", made["etag"].as_str().unwrap());
    let head = send(&stranger, "HEAD", path, &[], Body::empty()).await;
    assert_eq!(
        (
            head.status.as_u16(),
            header(&head, "content-length"),
            header(&head, "etag"),
            head.body.len()
        ),
        (200, PNG.len().to_string().as_str(), etag.as_str(), 0)
    );
    let changed = header(&head, "last-modified").to_owned();
    for (headers, status, body) in [
        (vec![("range", "bytes=1-3")], 206, &PNG[1..4]),
        (vec![("range", "bytes=-4")], 206, &PNG[PNG.len() - 4..]),
        (
            vec![("range", "bytes=1-3"), ("if-range", etag.as_str())],
            206,
            &PNG[1..4],
        ),
        (
            vec![("range", "bytes=1-3"), ("if-range", "\"other\"")],
            200,
            PNG,
        ),
        (vec![("if-none-match", etag.as_str())], 304, b""),
        (vec![("if-none-match", "\"other\"")], 200, PNG),
        (vec![("if-modified-since", changed.as_str())], 304, b""),
        (
            vec![
                ("if-none-match", "\"other\""),
                ("if-modified-since", changed.as_str()),
            ],
            200,
            PNG,
        ),
    ] {
        let got = send(&stranger, "GET", path, &headers, Body::empty()).await;
        assert_eq!(
            (got.status.as_u16(), got.body.as_slice()),
            (status, body),
            "{headers:?}"
        );
    }
    let beyond = send(
        &stranger,
        "GET",
        path,
        &[("range", "bytes=900-")],
        Body::empty(),
    )
    .await;
    assert_eq!(
        (beyond.status.as_u16(), header(&beyond, "content-range")),
        (416, format!("bytes */{}", PNG.len()).as_str())
    );
    assert_eq!(
        header(
            &stranger.get(&format!("{path}?download=logo.png")).await,
            "content-disposition"
        ),
        "attachment; filename=\"logo.png\""
    );

    // a form, as a browser sends it
    let form = "--x\r\ncontent-disposition: form-data; name=\"note\"\r\n\r\nhi\r\n--x\r\ncontent-disposition: form-data; name=\"file\"; filename=\"n.txt\"\r\ncontent-type: text/plain\r\n\r\nfrom a form\r\n--x--\r\n";
    let sent = put(
        &s.http,
        "/storage/v1/object/media/n.txt",
        "multipart/form-data; boundary=x",
        form,
    )
    .await;
    assert_eq!(
        (sent.status.as_u16(), sent.json()["content_type"].clone()),
        (201, json!("text/plain"))
    );
    assert_eq!(
        stranger.get("/storage/v1/files/media/n.txt").await.body,
        b"from a form"
    );

    // what the bucket does not take leaves nothing behind
    assert_eq!(
        put(
            &s.http,
            "/storage/v1/object/media/big",
            "text/plain",
            "x".repeat(1001)
        )
        .await
        .status,
        413
    );
    let endless =
        futures::stream::repeat_with(|| Ok::<_, std::io::Error>(Bytes::from_static(&[b'x'; 400])));
    assert_eq!(
        put(
            &s.http,
            "/storage/v1/object/media/big",
            "text/plain",
            Body::from_stream(endless)
        )
        .await
        .json()["error"],
        "file_too_large"
    );
    assert_eq!(
        put(
            &s.http,
            "/storage/v1/object/media/page",
            "image/png",
            "<html><script>1</script>"
        )
        .await
        .status,
        415
    );
    s.until("the refused files are gone", async || {
        s.on_disk() == 2 && s.count("SELECT count(*) FROM files.loose").await == 0
    })
    .await;

    let listed = s.http.get("/storage/v1/buckets").await.json();
    assert_eq!(
        listed,
        json!({"data": [{"name": "media", "public": true, "accepts": ["image/*", "text/plain"], "max_bytes": 1000}]})
    );
    let events: Vec<Value> = s
        .app
        .db()
        .await
        .unwrap()
        .query(
            "SELECT data FROM pb.events WHERE type = 'file.created' ORDER BY seq",
            &[],
        )
        .await
        .unwrap()
        .iter()
        .map(|r| r.get(0))
        .collect();
    assert_eq!(
        (events.len(), &events[0]["key"], &events[0]["replaced"]),
        (2, &json!("logos/a b.png"), &json!(false))
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn only_whole_files() {
    let s = server("files_whole").await;
    s.bucket(json!({"name": "docs"})).await;
    let path = "/storage/v1/object/docs/a.txt";
    assert_eq!(put(&s.http, path, "text/plain", "first").await.status, 201);
    // someone who stops in the middle: with an error, or by saying nothing more
    let broken =
        futures::stream::iter([Ok(Bytes::from("sec")), Err(std::io::Error::other("gone"))]);
    assert_eq!(
        put(&s.http, path, "text/plain", Body::from_stream(broken))
            .await
            .json()["error"],
        "upload_stopped"
    );
    let silent = futures::stream::iter([Ok::<_, std::io::Error>(Bytes::from("sec"))])
        .chain(futures::stream::pending());
    assert_eq!(
        put(&s.http, path, "text/plain", Body::from_stream(silent))
            .await
            .json()["error"],
        "upload_stopped"
    );
    // or who hangs up, so that nobody waits for the answer
    let silent = futures::stream::iter([Ok::<_, std::io::Error>(Bytes::from("sec"))])
        .chain(futures::stream::pending());
    let _ = tokio::time::timeout(
        Duration::from_millis(200),
        put(&s.http, path, "text/plain", Body::from_stream(silent)),
    )
    .await;
    assert_eq!(s.http.get(path).await.body, b"first");
    // a database that will not have it, once the bytes are stored
    s.app
        .db()
        .await
        .unwrap()
        .batch_execute("ALTER TABLE files.objects ADD CONSTRAINT no CHECK (name <> 'no.txt')")
        .await
        .unwrap();
    assert_eq!(
        put(&s.http, "/storage/v1/object/docs/no.txt", "text/plain", "x")
            .await
            .status,
        422
    );
    s.until("only the first file is left", async || {
        s.on_disk() == 1 && s.count("SELECT count(*) FROM files.loose").await == 0
    })
    .await;

    // replaced: the old bytes go; copied: they stay as long as one of the two does
    assert_eq!(put(&s.http, path, "text/plain", "second").await.status, 201);
    s.until("the first bytes are gone", async || s.on_disk() == 1)
        .await;
    assert_eq!(
        send(&s.http, "PUT", path, &[("if-none-match", "*")], "third")
            .await
            .status,
        412
    );
    assert_eq!(
        s.http
            .post("/storage/v1/copy/docs/a.txt", json!({"to": "b/c.txt"}))
            .await
            .status,
        200
    );
    assert_eq!(s.http.ask("DELETE", path, Value::Null).await.status, 204);
    assert_eq!(s.http.ask("DELETE", path, Value::Null).await.status, 404);
    s.until("the sweeper looked", async || {
        s.count("SELECT count(*) FROM files.loose").await == 0
    })
    .await;
    assert_eq!(
        s.http.get("/storage/v1/object/docs/b/c.txt").await.body,
        b"second"
    );
    assert_eq!(
        s.http
            .post("/storage/v1/move/docs/b/c.txt", json!({"to": "a.txt"}))
            .await
            .status,
        200
    );
    assert_eq!(
        (
            s.http.get(path).await.body.as_slice(),
            s.http
                .get("/storage/v1/object/docs/b/c.txt")
                .await
                .status
                .as_u16()
        ),
        (&b"second"[..], 404)
    );
    assert_eq!(
        put(&s.http, "/storage/v1/object/docs/z.txt", "text/plain", "z")
            .await
            .status,
        201
    );
    assert_eq!(
        s.http
            .post("/storage/v1/move/docs/z.txt", json!({"to": "a.txt"}))
            .await
            .status,
        409
    );
    // the same name at the same time: one of them, whole
    let both = futures::future::join_all((0..8).map(|i| {
        put(
            &s.http,
            "/storage/v1/object/docs/race",
            "text/plain",
            i.to_string().repeat(1000),
        )
    }))
    .await;
    assert!(both.iter().all(|a| a.status == 201));
    let won = s.http.get("/storage/v1/object/docs/race").await.body;
    assert!(won.len() == 1000 && won.iter().all(|b| *b == won[0]));
    s.until("the losers are gone", async || s.on_disk() == 3)
        .await;
    assert_eq!(
        s.http
            .ask("DELETE", "/storage/v1/manage/buckets/docs", Value::Null)
            .await
            .json()["error"],
        "bucket_not_empty"
    );
    assert_eq!(
        s.http
            .ask(
                "DELETE",
                "/storage/v1/manage/buckets/docs?files=delete",
                Value::Null
            )
            .await
            .status,
        204
    );
    s.until("nothing is left", async || s.on_disk() == 0).await;
}

#[tokio::test(flavor = "multi_thread")]
async fn only_ones_own() {
    let s = server("files_own").await;
    s.homes().await;
    let (ada, bob, visitor, stranger) =
        (s.person("ada"), s.person("bob"), s.visitor(), s.stranger());
    assert_eq!(
        put(
            &ada,
            "/storage/v1/object/homes/ada/secret.txt",
            "text/plain",
            "ada's"
        )
        .await
        .status,
        201
    );
    assert_eq!(
        ada.get("/storage/v1/object/homes/ada/secret.txt")
            .await
            .body,
        b"ada's"
    );
    // a guessed name and one that does not exist look the same
    for path in [
        "/storage/v1/object/homes/ada/secret.txt",
        "/storage/v1/files/homes/ada/secret.txt",
    ] {
        let (guessed, missing) = (
            bob.get(path).await,
            bob.get(&path.replace("secret", "other")).await,
        );
        assert_eq!(
            (guessed.status.as_u16(), guessed.json()),
            (404, missing.json())
        );
        assert_eq!(visitor.get(path).await.status, 401);
        assert_eq!(stranger.get(path).await.status, 401);
    }
    let into = put(
        &bob,
        "/storage/v1/object/homes/ada/mine.txt",
        "text/plain",
        "bob's",
    )
    .await;
    let over = put(
        &bob,
        "/storage/v1/object/homes/ada/secret.txt",
        "text/plain",
        "bob's",
    )
    .await;
    assert_eq!((into.status.as_u16(), into.json()), (403, over.json()));
    assert_eq!(
        put(
            &visitor,
            "/storage/v1/object/homes/ada/x",
            "text/plain",
            "x"
        )
        .await
        .status,
        401
    );
    assert_eq!(
        bob.ask(
            "DELETE",
            "/storage/v1/object/homes/ada/secret.txt",
            Value::Null
        )
        .await
        .status,
        404
    );
    assert_eq!(
        bob.post(
            "/storage/v1/copy/homes/ada/secret.txt",
            json!({"to": "bob/got.txt"})
        )
        .await
        .status,
        404
    );
    assert_eq!(
        ada.post(
            "/storage/v1/move/homes/ada/secret.txt",
            json!({"to": "bob/planted.txt"})
        )
        .await
        .status,
        403
    );
    // no way around the folder by writing the name another way
    for name in [
        "bob/../ada/x",
        "bob/%2e%2e/ada/x",
        "bob%2F..%2Fada%2Fx",
        "/ada/x",
        "bob//x",
        "bob/x%00",
        "bob%5C..%5Cx",
        "bob/.",
        "%2e%2e%2f%2e%2e%2fetc%2fpasswd",
    ] {
        for who in [&bob, &s.http] {
            assert_eq!(
                put(
                    who,
                    &format!("/storage/v1/object/homes/{name}"),
                    "text/plain",
                    "x"
                )
                .await
                .status,
                400,
                "{name}"
            );
        }
    }
    assert_eq!(
        put(
            &bob,
            "/storage/v1/object/homes/bob/b.txt",
            "text/plain",
            "b"
        )
        .await
        .status,
        201
    );
    // lists show one's own, folders included, and so does the count of them
    let list = bob.get("/storage/v1/list/homes").await.json();
    assert_eq!(
        (
            list["files"].as_array().unwrap().len(),
            &list["files"][0]["key"],
            &list["prefixes"]
        ),
        (1, &json!("bob/b.txt"), &json!(["bob/"]))
    );
    assert_eq!(visitor.get("/storage/v1/list/homes").await.status, 401);
    assert_eq!(
        s.http.get("/storage/v1/list/homes").await.json()["files"]
            .as_array()
            .unwrap()
            .len(),
        2
    );
    // nobody but servers manages, or uses a bucket that says nothing
    s.bucket(json!({"name": "quiet"})).await;
    assert_eq!(
        put(&ada, "/storage/v1/object/quiet/x", "text/plain", "x")
            .await
            .status,
        403
    );
    for path in [
        "/storage/v1/manage/buckets",
        "/storage/v1/manage/stats",
        "/storage/v1/manage/buckets/homes/objects",
    ] {
        assert_eq!(ada.get(path).await.status, 403);
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn pages_run_nowhere() {
    let s = server("files_pages").await;
    s.bucket(json!({"name": "open", "public": true})).await;
    for (name, kind, body) in [
        ("a.html", "text/html", "<script>alert(1)</script>"),
        ("b.svg", "image/svg+xml", "<svg onload=\"alert(1)\"/>"),
        (
            "c.png",
            "image/png",
            "<!doctype html><script>alert(1)</script>",
        ),
        (
            "d.xml",
            "application/xhtml+xml",
            "<html xmlns=\"http://www.w3.org/1999/xhtml\"/>",
        ),
        ("e.js", "text/javascript", "alert(1)"),
    ] {
        assert_eq!(
            put(
                &s.http,
                &format!("/storage/v1/object/open/{name}"),
                kind,
                body
            )
            .await
            .status,
            201
        );
        let got = s
            .stranger()
            .get(&format!("/storage/v1/files/open/{name}"))
            .await;
        assert!(
            header(&got, "content-disposition").starts_with("attachment")
                && header(&got, "content-security-policy").ends_with("sandbox")
                && header(&got, "x-content-type-options") == "nosniff",
            "{name}: {:?}",
            got.headers
        );
        assert_ne!(header(&got, "content-type"), "image/png");
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn lists_and_buckets() {
    let s = server("files_lists").await;
    s.bucket(json!({"name": "tree", "public": true})).await;
    for name in [
        "a.txt",
        "docs/1.txt",
        "docs/2.txt",
        "docs/deep/3.txt",
        "docs-x/4.txt",
        "docs0",
        "z/9.txt",
        "ü/ü.txt",
    ] {
        assert_eq!(
            put(
                &s.http,
                &format!("/storage/v1/object/tree/{}", name.replace('ü', "%C3%BC")),
                "text/plain",
                "12"
            )
            .await
            .status,
            201
        );
    }
    let (mut all, mut cursor) = (vec![], String::new());
    loop {
        let page = s
            .http
            .get(&format!(
                "/storage/v1/list/tree?limit=3&cursor={}",
                cursor.replace('ü', "%C3%BC")
            ))
            .await
            .json();
        if cursor.is_empty() {
            assert_eq!(page["prefixes"], json!(["docs-x/", "docs/", "z/", "ü/"]));
        }
        all.extend(
            page["files"]
                .as_array()
                .unwrap()
                .iter()
                .map(|f| f["key"].as_str().unwrap().to_owned()),
        );
        cursor = page["cursor"].as_str().unwrap().to_owned();
        if cursor.is_empty() {
            break;
        }
    }
    assert_eq!(
        all,
        [
            "a.txt",
            "docs-x/4.txt",
            "docs/1.txt",
            "docs/2.txt",
            "docs/deep/3.txt",
            "docs0",
            "z/9.txt",
            "ü/ü.txt"
        ]
    );
    let docs = s
        .http
        .get("/storage/v1/list/tree?prefix=docs/")
        .await
        .json();
    assert_eq!(
        (docs["files"].as_array().unwrap().len(), &docs["prefixes"]),
        (3, &json!(["docs/deep/"]))
    );
    // a public bucket is read by name, not looked through
    assert_eq!(s.visitor().get("/storage/v1/list/tree").await.status, 401);
    let level = s
        .http
        .get("/storage/v1/manage/buckets/tree/objects?prefix=docs/")
        .await
        .json();
    assert_eq!(
        (
            &level["total"],
            &level["folders"],
            &level["data"][0]["name"]
        ),
        (&json!(2), &json!(["docs/deep/"]), &json!("docs/1.txt"))
    );
    assert_eq!(
        s.http
            .get("/storage/v1/manage/buckets/tree/objects?q=DEEP")
            .await
            .json()["total"],
        1
    );
    let stats = s.http.get("/storage/v1/manage/stats").await.json();
    assert_eq!(
        (
            &stats["count"],
            &stats["bytes"],
            &stats["buckets"][0]["name"]
        ),
        (&json!(8), &json!(16), &json!("tree"))
    );
    assert_eq!(pawabase_files::totals(&s.app).await.unwrap(), (8, 16));

    // policies: checked when saved, and written down where they are used
    s.policy("staff", json!({"eq": ["$auth.user_id", "ada"]}))
        .await;
    let change = |body: Value| s.http.ask("PATCH", "/storage/v1/manage/buckets/tree", body);
    for bad in [
        json!({"policies": {"read": {"policy": "nobody"}}}),
        json!({"policies": {"read": {"eq": ["$record.colour", "red"]}}}),
        json!({"policies": {"raed": true}}),
        json!({"max_size": 0}),
        json!({"types": ["png"]}),
        json!({"name": "other"}),
        json!({"x": 1}),
    ] {
        assert_eq!(change(bad.clone()).await.status, 400, "{bad}");
    }
    let saved = change(json!({"policies": {"write": {"policy": "staff"}, "list": {"policy": "staff"}}, "max_size": 10})).await;
    assert_eq!(
        (saved.status.as_u16(), &saved.json()["public"]),
        (200, &json!(true)),
        "{}",
        saved.json()
    );
    assert_eq!(
        s.person("ada").get("/storage/v1/list/tree").await.status,
        200
    );
    assert_eq!(
        s.person("bob").get("/storage/v1/list/tree").await.status,
        403
    );
    assert_eq!(s.count("SELECT count(*) FROM pb.policy_uses WHERE policy = 'staff' AND place IN ('files:tree.write', 'files:tree.list')").await, 2);
    assert_eq!(
        change(json!({"policies": {"list": null}})).await.status,
        200
    );
    assert_eq!(s.count("SELECT count(*) FROM pb.policy_uses").await, 1);
    assert_eq!(
        s.http
            .ask(
                "DELETE",
                "/storage/v1/manage/buckets/tree?files=delete",
                Value::Null
            )
            .await
            .status,
        204
    );
    assert_eq!(s.count("SELECT count(*) FROM pb.policy_uses").await, 0);
    assert_eq!(
        s.http
            .with(SECRET, None)
            .get("/storage/v1/list/tree")
            .await
            .status,
        404
    );
}

/// A file much larger than what is held of it at any time: it comes in and goes out as it is read.
#[tokio::test(flavor = "multi_thread")]
async fn large_files_stream() {
    let s = server("files_large").await;
    s.bucket(json!({"name": "big", "max_size": 1 << 30})).await;
    const PIECE: usize = 1 << 20;
    const PIECES: usize = 200;
    let body = futures::stream::iter(
        (0..PIECES).map(|i| Ok::<_, std::io::Error>(Bytes::from(vec![i as u8; PIECE]))),
    );
    let (before, most) = (memory(), Arc::new(AtomicUsize::new(0)));
    let watch = tokio::spawn({
        let most = most.clone();
        async move {
            loop {
                most.fetch_max(memory(), Ordering::Relaxed);
                tokio::time::sleep(Duration::from_millis(20)).await;
            }
        }
    });
    let made = put(
        &s.http,
        "/storage/v1/object/big/film",
        "application/octet-stream",
        Body::from_stream(body),
    )
    .await;
    assert_eq!(
        (made.status.as_u16(), &made.json()["size"]),
        (201, &json!(PIECE * PIECES))
    );
    watch.abort();
    let grown = most.load(Ordering::Relaxed).saturating_sub(before);
    assert!(grown < 100 << 20, "grew by {grown} bytes");
    let part = send(
        &s.http,
        "GET",
        "/storage/v1/object/big/film",
        &[(
            "range",
            &format!("bytes={}-{}", PIECE * 150 - 1, PIECE * 150),
        )],
        Body::empty(),
    )
    .await;
    assert_eq!(part.body, [149, 150]);
}
/// What this program holds now, in bytes.
fn memory() -> usize {
    let out = std::process::Command::new("ps")
        .args(["-o", "rss=", "-p", &std::process::id().to_string()])
        .output()
        .unwrap();
    String::from_utf8_lossy(&out.stdout)
        .trim()
        .parse::<usize>()
        .unwrap_or(0)
        << 10
}
