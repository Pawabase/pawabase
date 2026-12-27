//! Files over HTTP, links and uploads.

mod common;

use ax1s_http::{Axis, TestApp, get, options};
use ax1s_storage::*;
use common::{KEY, all, noise};
use serde_json::{Value, json};

#[get("/files/{*name}")]
async fn file(name: String, want: Want, files: Storage) -> Result<Served> {
    files.serve(name, &want).await
}

fn app(files: &Storage) -> TestApp {
    Axis::new(options! { routes: [file], share: [files.clone()] }).test()
}

#[tokio::test(flavor = "multi_thread")]
async fn serves() -> Result<()> {
    for (kind, files, ..) in &all().await {
        files.put("a/film.mp4", "0123456789").await?;
        let app = app(files);
        let ask = |name: &str, value: &str| app.get("/files/a/film.mp4").header(name, value);
        let reply = app.get("/files/a/film.mp4").await;
        assert_eq!((reply.status().as_u16(), reply.text().as_str()), (200, "0123456789"), "{kind}");
        for (name, value) in [
            ("content-type", "video/mp4"),
            ("content-length", "10"),
            ("accept-ranges", "bytes"),
            ("x-content-type-options", "nosniff"),
            ("cache-control", "no-cache"),
        ] {
            assert_eq!(reply.header(name), Some(value), "{kind}");
        }
        assert_eq!(reply.header("content-disposition"), None);
        let etag = reply.header("etag").unwrap().to_owned();

        let part = ask("range", "bytes=2-4").await;
        assert_eq!((part.status().as_u16(), part.text().as_str()), (206, "234"), "{kind}");
        assert_eq!(part.header("content-range"), Some("bytes 2-4/10"), "{kind}");
        assert_eq!(part.header("content-length"), Some("3"), "{kind}");
        assert_eq!(ask("range", "bytes=-2").await.text(), "89", "{kind}");
        assert_eq!(ask("range", "bytes=0-1,3-4").await.status(), 200, "{kind}");
        let none = ask("range", "bytes=10-").await;
        assert_eq!(
            (none.status().as_u16(), none.header("content-range")),
            (416, Some("bytes */10")),
            "{kind}"
        );

        for has in [etag.clone(), format!("W/{etag}"), format!("\"x\", {etag}"), "*".into()] {
            let same = ask("if-none-match", &has).await;
            assert_eq!((same.status().as_u16(), same.text().as_str()), (304, ""), "{kind} {has}");
            assert_eq!(same.header("etag"), Some(etag.as_str()), "{kind}");
        }
        assert_eq!(ask("if-none-match", "\"x\"").await.status(), 200, "{kind}");
        assert_eq!(
            ask("range", "bytes=0-1").header("if-range", &etag).await.status(),
            206,
            "{kind}"
        );
        assert_eq!(
            ask("range", "bytes=0-1").header("if-range", "\"x\"").await.status(),
            200,
            "{kind}"
        );
        let head = app.head("/files/a/film.mp4").await;
        assert_eq!(
            (head.text().as_str(), head.header("content-length")),
            ("", Some("10")),
            "{kind}"
        );
        assert_eq!(app.get("/files/a/none").await.status(), 404, "{kind}");
        assert_eq!(app.get("/files/a/%2e%2e/%2e%2e/etc/passwd").await.status(), 400, "{kind}");

        // What could run is saved, and could do nothing.
        for name in ["x.svg", "x.html", "ü.xml"] {
            files.put(name, "<script>alert(1)</script>").await?;
            let reply = app.get(&format!("/files/{}", name.replace('ü', "%C3%BC"))).await;
            assert!(
                reply.header("content-disposition").unwrap().starts_with("attachment"),
                "{kind}"
            );
            assert!(
                reply.header("content-security-policy").unwrap().ends_with("sandbox"),
                "{kind}"
            );
        }
    }
    Ok(())
}

/// What a browser does with an [`Upload`].
async fn send(app: Option<&TestApp>, upload: &Value, bytes: &[u8]) -> Vec<u16> {
    let size = upload["part_size"].as_u64().unwrap().max(1) as usize;
    let links = upload["links"].as_array().unwrap();
    let mut all = Vec::new();
    for (i, link) in links.iter().enumerate() {
        let part = bytes[i * size..(i * size + size).min(bytes.len())].to_vec();
        let link = link.as_str().unwrap();
        let headers = upload["headers"].as_object().unwrap();
        let status = match app {
            Some(app) => {
                let path = link.strip_prefix("https://example.com").unwrap();
                app.request(ax1s_http::Method::PUT, path).body(part).await.status().as_u16()
            }
            None => {
                let mut request = reqwest::Client::new().put(link);
                // Browsers say so themselves.
                if part.is_empty() {
                    request = request.header("content-length", "0");
                }
                request = request.body(part);
                for (name, value) in headers {
                    request = request.header(name, value.as_str().unwrap());
                }
                request.send().await.unwrap().status().as_u16()
            }
        };
        all.push(status);
    }
    all
}

#[tokio::test(flavor = "multi_thread")]
async fn links_and_uploads() -> Result<()> {
    for (kind, files, ..) in all().await {
        if kind == "memory" {
            assert!(files.link("a", "1h").await.is_err());
        }
        let files = files.links("https://example.com/f/", KEY)?;
        let own = Axis::new(options! { groups: { "/f": files.routes() }, max_body: "10mb" }).test();
        let app = (kind != "s3").then_some(&own);
        let read = async |link: &str| -> (u16, String, String) {
            match app {
                Some(app) => {
                    let reply = app.get(link.strip_prefix("https://example.com").unwrap()).await;
                    let save = reply.header("content-disposition").unwrap_or_default().into();
                    (reply.status().as_u16(), reply.text(), save)
                }
                None => {
                    let reply = reqwest::get(link).await.unwrap();
                    let save = reply.headers().get("content-disposition");
                    let save = save.map(|v| v.to_str().unwrap().to_owned()).unwrap_or_default();
                    (reply.status().as_u16(), reply.text().await.unwrap(), save)
                }
            }
        };
        let name = "p/Zoë & 1+1.jpg";
        files.put(name, "a cat").await?;
        let link = files.link(name, "1h").await?;
        assert_eq!(read(&link).await, (200, "a cat".into(), String::new()), "{kind} {link}");
        let link = files.within("p")?.link("Zoë & 1+1.jpg", "1h").download("cät \".jpg").await?;
        let (status, _, save) = read(&link).await;
        assert_eq!(status, 200, "{kind}");
        if kind != "s3" {
            let right = "attachment; filename=\"c_t _.jpg\"; filename*=UTF-8''c%C3%A4t%20%22.jpg";
            assert_eq!(save, right, "{kind}");
        }
        // For another file, or with one letter changed.
        files.put("p/other", "x").await?;
        let other = files.link("p/other", "1h").await?;
        let (path, _) = other.split_once('?').unwrap();
        let (_, signed) = link.split_once('?').unwrap();
        assert_eq!(read(&format!("{path}?{signed}")).await.0, 403, "{kind}");
        let last = if link.ends_with('0') { '1' } else { '0' };
        assert_eq!(read(&format!("{}{last}", &link[..link.len() - 1])).await.0, 403, "{kind}");
        assert_eq!(read(path).await.0, 403, "{kind}");
        let short = files.link(name, "1s").await?;
        tokio::time::sleep(std::time::Duration::from_millis(2100)).await;
        assert_eq!(read(&short).await.0, 403, "{kind}");
        assert!(files.link(name, "8d").await.is_err() && files.link("../a", "1h").await.is_err());

        // A small one, and one in parts.
        for size in [0, 5, 20 << 20] {
            let bytes = noise(size);
            let upload = files.upload("up/new.png", size as u64).metadata("by", "Zoë").await?;
            let json = json!(upload);
            assert_eq!(upload.links.len(), if size > 1000 { 3 } else { 1 }, "{kind}");
            let done = send(app, &json, &bytes).await;
            assert!(done.iter().all(|status| *status == 200), "{kind} {size}: {done:?}");
            let info = files.finish_upload("up/new.png", upload.id.as_deref()).await?;
            assert_eq!(info.size, size as u64, "{kind}");
            let info = files.info("up/new.png").await?;
            assert_eq!(info.metadata["by"], "Zoë", "{kind}");
            assert_eq!(info.content_type.as_deref(), Some("image/png"), "{kind}");
            assert!(files.get("up/new.png").await? == bytes, "{kind}");
        }
        // Another size than was said.
        let upload = json!(files.upload("up/x", 5).await?);
        for bytes in ["1234", "123456"] {
            let mut upload = upload.clone();
            upload["part_size"] = json!(99);
            let done = send(app, &upload, bytes.as_bytes()).await;
            assert!(done[0] >= 400, "{kind} {bytes}: {done:?}");
        }
        assert!(files.finish_upload("up/x", None).await.is_err(), "{kind}");
        // A part is missing.
        let upload = files.upload("up/y", 20 << 20).await?;
        assert!(files.finish_upload("up/y", upload.id.as_deref()).await.is_err(), "{kind}");
        assert!(files.finish_upload("up/z", upload.id.as_deref()).await.is_err(), "{kind}");
        files.cancel_upload("up/y", upload.id.as_deref().unwrap()).await?;
        // A link for reading does not write.
        if let Some(app) = app {
            let link = files.link(name, "1h").await?;
            let path = link.strip_prefix("https://example.com").unwrap();
            assert_eq!(app.put(path).body("x").await.status(), 403, "{kind}");
        }
    }
    Ok(())
}

/// Over a real connection, where the app takes no more than 2 MB elsewhere.
#[tokio::test(flavor = "multi_thread")]
async fn parts_are_larger_than_other_bodies() -> Result<()> {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
    let address = format!("http://{}", listener.local_addr()?);
    let files = Storage::memory().links(&format!("{address}/f"), KEY)?;
    #[ax1s_http::post("/other")]
    async fn other(body: ax1s_http::Body) -> Result<String> {
        Ok(body.bytes("9mb").await?.len().to_string())
    }
    let app = Axis::new(options! { routes: [other], groups: { "/f": files.routes() } });
    tokio::spawn(app.serve(listener));
    let bytes = noise(17 << 20);
    let upload = files.upload("a", bytes.len() as u64).await?;
    assert_eq!(send(None, &json!(upload), &bytes).await, [200, 200, 200]);
    files.finish_upload("a", upload.id.as_deref()).await?;
    assert!(files.get("a").await? == bytes);
    let other = reqwest::Client::new().post(format!("{address}/other"));
    // The answer comes before all is sent, and not every client looks at it then.
    let refused = other.body(bytes).send().await.map_or(413, |reply| reply.status().as_u16());
    assert_eq!(refused, 413);
    Ok(())
}
