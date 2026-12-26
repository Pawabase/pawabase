//! For tests: a fresh database, and a client that asks a router in memory.
//!
//! Only there with the feature `testing`. The tests need a Postgres at `TEST_POSTGRES`; how to
//! start one is in `docs/BUILDING.md`.

use std::{env, net::Ipv4Addr, sync::Arc, time::Duration};

use axum::{
    Router,
    body::{Body, to_bytes},
    http::{HeaderMap, Request, StatusCode},
    middleware::from_fn_with_state,
};
use serde_json::Value;
use tokio_postgres::NoTls;
use tower::ServiceExt;

use crate::{
    App,
    access::identify,
    db::Migrations,
    settings::{Functions, Settings, Storage},
};

/// The keys of every test's project.
pub const PUBLISHABLE: &str = "pb_pk_test";
pub const SECRET: &str = "pb_sk_test";

/// Settings for a project whose database is called `name`.
pub fn settings(name: &str) -> Settings {
    // the program chooses this when it starts; built together, the crates bring two to choose from
    let _ = rustls::crypto::ring::default_provider().install_default();
    let server = env::var("TEST_POSTGRES")
        .unwrap_or_else(|_| "postgres://postgres:postgres@127.0.0.1:15440".into());
    Settings {
        database_url: format!("{server}/{name}"),
        database_connections: 8,
        statement_timeout: Duration::from_secs(10),
        listen: (Ipv4Addr::LOCALHOST, 0).into(),
        tls_listen: None,
        tls_cert: None,
        tls_key: None,
        tls_domains: vec![],
        public_url: "http://localhost:8000".into(),
        data: env::temp_dir().join(format!("pawabase-{name}-{}", crate::id())),
        secret: "a secret only used by the tests, long enough".into(),
        publishable_key: Some(PUBLISHABLE.into()),
        secret_key: Some(SECRET.into()),
        admin_email: None,
        admin_password: None,
        allowed_origins: vec![],
        // So that a test can say which address it asks from: see `Client::ip`.
        trusted_proxies: 1,
        rate_per_minute: 0,
        max_body: 10 << 20,
        studio: "studio/dist".into(),
        functions: Functions {
            on: true,
            memory: 64 << 20,
            time: Duration::from_secs(10),
            at_once: 8,
            // The services tests ask are on this machine.
            private_network: true,
            runner: concat!(env!("CARGO_MANIFEST_DIR"), "/../../runner/runner.wasm").into(),
            esbuild: env::var("ESBUILD")
                .unwrap_or_else(|_| "esbuild".into())
                .into(),
        },
        storage: Storage::default(),
        smtp_url: None,
        mail_from: None,
    }
}

/// A project with a database of its own, made again each time. Two tests that run at once need
/// two names.
pub async fn app(name: &str, parts: &[Migrations]) -> Arc<App> {
    let settings = settings(name);
    let server = settings.database_url.rsplit_once('/').unwrap().0.to_owned() + "/postgres";
    let (client, line) = tokio_postgres::connect(&server, NoTls)
        .await
        .expect("the test database (docs/BUILDING.md)");
    tokio::spawn(line);
    client
        .batch_execute(&format!("DROP DATABASE IF EXISTS \"{name}\" WITH (FORCE)"))
        .await
        .unwrap();
    client
        .batch_execute(&format!("CREATE DATABASE \"{name}\""))
        .await
        .unwrap();
    App::open(settings, parts).await.unwrap()
}

/// Asks a part's addresses without a network, as the whole program would.
#[derive(Clone)]
pub struct Client {
    router: Router,
    /// Sent as `apikey`. Empty: none.
    pub key: String,
    /// Sent as a bearer token.
    pub token: Option<String>,
    /// The address it seems to ask from.
    pub ip: String,
}

#[derive(Debug)]
pub struct Answer {
    pub status: StatusCode,
    pub headers: HeaderMap,
    pub body: Vec<u8>,
}

impl Answer {
    /// The body as JSON, or null when it is none.
    pub fn json(&self) -> Value {
        serde_json::from_slice(&self.body).unwrap_or(Value::Null)
    }
}

impl Client {
    pub fn new(app: &Arc<App>, router: Router<Arc<App>>, key: &str) -> Self {
        let router = router
            .layer(from_fn_with_state(app.clone(), identify))
            .with_state(app.clone());
        Self {
            router,
            key: key.into(),
            token: None,
            ip: "203.0.113.7".into(),
        }
    }

    /// The same client as someone else.
    pub fn with(&self, key: &str, token: Option<&str>) -> Self {
        Self {
            key: key.into(),
            token: token.map(Into::into),
            ..self.clone()
        }
    }

    pub async fn send(&self, mut request: Request<Body>) -> Answer {
        let headers = request.headers_mut();
        if !self.key.is_empty() {
            headers.insert("apikey", self.key.parse().unwrap());
        }
        if let Some(token) = &self.token {
            headers.insert("authorization", format!("Bearer {token}").parse().unwrap());
        }
        headers.insert("x-forwarded-for", self.ip.parse().unwrap());
        let response = self.router.clone().oneshot(request).await.unwrap();
        Answer {
            status: response.status(),
            headers: response.headers().clone(),
            body: to_bytes(response.into_body(), usize::MAX)
                .await
                .unwrap()
                .to_vec(),
        }
    }

    /// Sends JSON, or no body when `body` is null.
    pub async fn ask(&self, method: &str, path: &str, body: Value) -> Answer {
        let request = Request::builder().method(method).uri(path);
        let request = if body.is_null() {
            request.body(Body::empty())
        } else {
            request
                .header("content-type", "application/json")
                .body(Body::from(body.to_string()))
        };
        self.send(request.unwrap()).await
    }

    pub async fn get(&self, path: &str) -> Answer {
        self.ask("GET", path, Value::Null).await
    }

    pub async fn post(&self, path: &str, body: Value) -> Answer {
        self.ask("POST", path, body).await
    }
}
