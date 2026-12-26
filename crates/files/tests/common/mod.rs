#![allow(dead_code)]
use axum::{body::Body, http::Request};
use kernel::{
    App, Caller,
    app::Changed,
    keys::issue,
    testing::{self, Answer, Client, PUBLISHABLE, SECRET},
};
use pawabase_files::{Limits, MIGRATIONS, install_with};
use serde_json::{Value, json};
use std::{sync::Arc, time::Duration};

pub const PNG: &[u8] = b"\x89PNG\r\n\x1a\nnot really a picture";
pub fn quick() -> Limits {
    Limits {
        linger: Duration::ZERO,
        sweep: Duration::from_millis(100),
        idle: Duration::from_millis(500),
        ..Limits::default()
    }
}

pub struct Server {
    pub app: Arc<App>,
    pub http: Client,
}
pub async fn server(name: &str) -> Server {
    on(testing::app(name, &[MIGRATIONS]).await).await
}
pub async fn on(app: Arc<App>) -> Server {
    let routes = install_with(&app, quick()).await.unwrap();
    Server {
        http: Client::new(&app, routes, SECRET),
        app,
    }
}
impl Server {
    pub fn person(&self, id: &str) -> Client {
        let caller = Caller {
            kind: "user".into(),
            id: id.into(),
            session: format!("session-{id}"),
            ..Default::default()
        };
        self.http.with(
            PUBLISHABLE,
            Some(&self.app.keys().sign(&issue(&caller, "test", 600))),
        )
    }
    /// With the key every visitor has.
    pub fn visitor(&self) -> Client {
        self.http.with(PUBLISHABLE, None)
    }
    /// With nothing.
    pub fn stranger(&self) -> Client {
        self.http.with("", None)
    }
    pub async fn bucket(&self, bucket: Value) {
        let made = self.http.post("/storage/v1/manage/buckets", bucket).await;
        assert_eq!(made.status, 201, "{}", made.json());
    }
    /// Everyone has a folder of their own, named like them.
    pub async fn homes(&self) {
        self.bucket(json!({"name": "homes", "policies": {"read": {"eq": ["$record.owner_id", "$auth.user_id"]}, "write": {"all": [{"eq": ["$record.owner_id", "$auth.user_id"]}, {"eq": ["$record.folder", "$auth.user_id"]}]}}})).await;
    }
    pub async fn policy(&self, name: &str, policy: Value) {
        self.app
            .db()
            .await
            .unwrap()
            .execute(
                "INSERT INTO pb.policies (name, condition) VALUES ($1, $2)",
                &[&name, &policy],
            )
            .await
            .unwrap();
        self.app.changed(Changed::Catalog).await.unwrap();
    }
    pub async fn count(&self, sql: &str) -> i64 {
        self.app
            .db()
            .await
            .unwrap()
            .query_one(sql, &[])
            .await
            .unwrap()
            .get(0)
    }
    /// What the folder holds, in whatever part of it.
    pub fn on_disk(&self) -> usize {
        fn all(at: std::path::PathBuf) -> usize {
            std::fs::read_dir(at).map_or(0, |d| {
                d.flatten()
                    .map(|e| if e.path().is_dir() { all(e.path()) } else { 1 })
                    .sum()
            })
        }
        all(self.app.settings.data.join("files/blobs"))
            + all(self.app.settings.data.join("files/tmp"))
    }
    pub async fn until(&self, what: &str, done: impl AsyncFn() -> bool) {
        for _ in 0..100 {
            if done().await {
                return;
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
        panic!("never: {what}");
    }
}
pub async fn put(who: &Client, path: &str, kind: &str, body: impl Into<Body>) -> Answer {
    send(who, "PUT", path, &[("content-type", kind)], body).await
}
pub async fn send(
    who: &Client,
    method: &str,
    path: &str,
    headers: &[(&str, &str)],
    body: impl Into<Body>,
) -> Answer {
    let mut request = Request::builder().method(method).uri(path);
    for (name, value) in headers {
        request = request.header(*name, *value);
    }
    who.send(request.body(body.into()).unwrap()).await
}
pub fn header<'a>(answer: &'a Answer, name: &str) -> &'a str {
    answer.headers.get(name).map_or("", |v| v.to_str().unwrap())
}
/// The part of a link after our address.
pub fn path(link: &Value) -> String {
    link["url"]
        .as_str()
        .unwrap()
        .strip_prefix("http://localhost:8000")
        .unwrap()
        .to_owned()
}
