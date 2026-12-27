//! Forms with files, folders and HTTPS.
#![cfg(all(feature = "multipart", feature = "folder", feature = "tls"))]

use ax1s_http::*;
use tokio::{net::TcpListener, sync::oneshot};

#[post("/photos")]
async fn upload(mut form: Multipart) -> Result<String> {
    let mut said = Vec::new();
    while let Some(part) = form.next().await? {
        let (name, file) = (part.name().to_owned(), part.file_name().map(str::to_owned));
        said.push(format!("{name} {file:?} {}", part.text("20b").await?));
    }
    Ok(said.join(", "))
}

#[tokio::test]
async fn forms_with_files() {
    let app = Axis::new(options! { routes: [upload], max_body: "1kb" }).test();
    let form = |body: String| {
        app.post("/photos").header("content-type", "multipart/form-data; boundary=x").body(body)
    };
    let send = |text: &str| {
        form(format!(
            "--x\r\ncontent-disposition: form-data; name=\"title\"\r\n\r\nHello\r\n--x\r\n\
             content-disposition: form-data; name=\"photo\"; filename=\"a.txt\"\r\n\
             content-type: text/plain\r\n\r\n{text}\r\n--x--\r\n"
        ))
    };
    assert_eq!(send("abc").await.text(), "title None Hello, photo Some(\"a.txt\") abc");
    assert_eq!(send(&"a".repeat(30)).await.status(), 413);
    assert_eq!(form("--x\r\ncontent-dis".into()).await.status(), 400);
    let no = app.post("/photos").header("content-type", "text/plain").body("x").await;
    assert!(no.text().contains("not_a_form"));
}

#[tokio::test]
async fn a_folder_shows_its_files_and_nothing_else() {
    let root = tempfile::tempdir().unwrap();
    let dist = root.path().join("dist");
    std::fs::create_dir_all(dist.join("a")).unwrap();
    std::fs::write(root.path().join("secret"), "no").unwrap();
    std::fs::write(dist.join(".env"), "no").unwrap();
    std::fs::write(dist.join("a/b c.txt"), "0123456789").unwrap();
    std::fs::write(dist.join("app.js"), "plain").unwrap();
    std::fs::write(dist.join("app.js.gz"), "zipped").unwrap();
    let pages = Folder::new(&dist);
    let app = Axis::new(options! {
        fallback: move |req: Request| {
            let pages = pages.clone();
            async move { pages.answer(req).await }
        },
    });
    let app = app.test();

    let whole = app.get("/a/b%20c.txt").await;
    assert_eq!((whole.status().as_u16(), whole.text().as_str()), (200, "0123456789"));
    assert_eq!(whole.header("content-type"), Some("text/plain; charset=utf-8"));
    let tag = whole.header("etag").unwrap();
    assert_eq!(app.get("/a/b%20c.txt").header("if-none-match", tag).await.status(), 304);
    let part = app.get("/a/b%20c.txt").header("range", "bytes=2-4").await;
    assert_eq!((part.status().as_u16(), part.text().as_str()), (206, "234"));
    assert_eq!(part.header("content-range"), Some("bytes 2-4/10"));
    assert_eq!(app.get("/a/b%20c.txt").header("range", "bytes=50-").await.status(), 416);

    assert_eq!(app.get("/app.js").await.text(), "plain");
    let zipped = app.get("/app.js").header("accept-encoding", "br, gzip").await;
    assert_eq!(zipped.text(), "zipped");
    assert_eq!(zipped.header("content-encoding"), Some("gzip"));
    assert_eq!(app.get("/app.js").header("accept-encoding", "gzip;q=0").await.text(), "plain");

    let outside =
        ["/../secret", "/%2e%2e/secret", "/a/..%2f..%2fsecret", "/.env", "/a", "/", "/no"];
    for path in outside {
        assert_eq!(app.get(path).await.status(), 404, "{path}");
    }
    assert_eq!(app.post("/app.js").await.status(), 404);
}

#[tokio::test]
async fn speaks_https() {
    let _ = rustls::crypto::ring::default_provider().install_default();
    let made = rcgen::generate_simple_self_signed(["localhost".to_owned()]).unwrap();
    let root = tempfile::tempdir().unwrap();
    let (cert, key) = (root.path().join("cert.pem"), root.path().join("key.pem"));
    std::fs::write(&cert, made.cert.pem()).unwrap();
    std::fs::write(&key, made.signing_key.serialize_pem()).unwrap();
    assert!(Tls::files(&key, &cert).is_err());

    let app = Axis::new(options! {
        routes: [get("/", async |Peer(peer): Peer| format!("Hello {}", peer.ip()))],
        tls: Tls::files(&cert, &key).unwrap(),
    });
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let port = listener.local_addr().unwrap().port();
    let (stop, stopped) = oneshot::channel::<()>();
    let server = tokio::spawn(app.serve_until(listener, async { drop(stopped.await) }));

    let trusted = reqwest::Certificate::from_pem(made.cert.pem().as_bytes()).unwrap();
    let client = reqwest::Client::builder().add_root_certificate(trusted).build().unwrap();
    let answer = client.get(format!("https://localhost:{port}/")).send().await.unwrap();
    assert_eq!(answer.version(), reqwest::Version::HTTP_2);
    assert_eq!(answer.text().await.unwrap(), "Hello 127.0.0.1");
    drop(client);
    stop.send(()).unwrap();
    server.await.unwrap().unwrap();
}
