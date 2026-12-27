//! Uploads from a browser, straight to the storage: `cargo run -p ax1s-storage --example app`
//!
//! Here the storage is a folder, so the app answers the links itself. With `Storage::s3` the rest
//! stays as it is, and the files never pass through the app.

use ax1s_http::{Axis, Input, Response, Result, get, options, post};
use ax1s_storage::{Page, Served, Storage, Upload, Want};
use serde_json::{Value, json};

#[derive(Input)]
struct NewFile {
    #[check(len(1..=200))]
    name: String,
    size: u64,
}

#[derive(Input)]
struct Sent {
    name: String,
    id: Option<String>,
}

#[post("/uploads")]
async fn begin(file: NewFile, files: Storage) -> Result<ax1s_http::Json<Upload>> {
    Ok(ax1s_http::Json(files.upload(file.name, file.size).await?))
}

#[post("/uploads/finish")]
async fn finish(sent: Sent, files: Storage) -> Result<Value> {
    let info = files.finish_upload(&sent.name, sent.id.as_deref()).await?;
    Ok(json!({ "name": info.name, "size": info.size }))
}

#[get("/list")]
async fn list(files: Storage) -> Result<ax1s_http::Json<Page>> {
    Ok(ax1s_http::Json(files.list("").folders().await?))
}

#[get("/see/{*name}")]
async fn see(name: String, want: Want, files: Storage) -> Result<Served> {
    files.serve(name, &want).await
}

#[get("/")]
async fn page() -> Response {
    const PAGE: &str = r#"<!doctype html><meta charset="utf-8"><title>Uploads</title>
        <input type="file"><progress value="0"></progress><p></p>
        <script type="module">
          import { send } from "/upload.js";
          const post = (path, body) => fetch(path, {
            method: "POST", body: JSON.stringify(body), headers: { "content-type": "application/json" },
          }).then((answer) => answer.json());
          document.querySelector("input").onchange = async ({ target: { files: [file] } }) => {
            const upload = await post("/uploads", { name: file.name, size: file.size });
            const bar = document.querySelector("progress");
            await send(file, upload, { progress: (part) => (bar.value = part) });
            const done = await post("/uploads/finish", { name: file.name, id: upload.id });
            document.querySelector("p").textContent = `${done.name}: ${done.size} bytes`;
          };
        </script>"#;
    text("text/html; charset=utf-8", PAGE)
}

#[get("/upload.js")]
async fn script() -> Response {
    text("text/javascript", include_str!("../js/upload.js"))
}

fn text(kind: &'static str, text: &'static str) -> Response {
    let mut answer = Response::new(text.into());
    let kind = ax1s_http::HeaderValue::from_static(kind);
    answer.headers_mut().insert(ax1s_http::header::CONTENT_TYPE, kind);
    answer
}

#[tokio::main]
async fn main() -> Result {
    let port = std::env::var("PORT").unwrap_or("3000".into());
    let folder = std::env::temp_dir().join("ax1s-storage-app");
    let address = format!("http://localhost:{port}/files");
    // In a real app, the key comes from the environment.
    let files =
        Storage::local(folder)?.links(&address, "only for trying it, and never for more")?;
    let app = Axis::new(options! {
        routes: [page, script, begin, finish, list, see],
        groups: { "/files": files.routes() },
        share: [files],
    });
    println!("http://localhost:{port}");
    app.listen(format!("127.0.0.1:{port}")).await
}
