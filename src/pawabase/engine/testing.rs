//! For tests: a fresh database, and a client that asks a router in memory.
//!
//! Only there with the feature `testing`. The tests need a Postgres at `TEST_POSTGRES`; how to
//! start one is in `docs/BUILDING.md`.

use ax1s_http::{Axis, Body, HeaderMap, Options, Request, Status, options};
use std::{env, net::Ipv4Addr, sync::Arc, time::Duration};

use ax1s_db::Db;
use serde_json::Value;

use crate::engine::{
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
    crate::engine::crypto::choose_tls();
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
        data: env::temp_dir().join(format!("pawabase-{name}-{}", crate::engine::id())),
        secret: "a secret only used by the tests, long enough".into(),
        publishable_key: Some(PUBLISHABLE.into()),
        secret_key: Some(SECRET.into()),
        admin_email: None,
        admin_password: None,
        cloud_keys: vec![],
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
            runner: concat!(env!("CARGO_MANIFEST_DIR"), "/../../../runners/javascript/runner.wasm").into(),
            esbuild: env::var("ESBUILD").unwrap_or_else(|_| "esbuild".into()).into(),
        },
        storage: Storage::default(),
        smtp_url: None,
        mail_from: None,
        // Nobody is there: a test that wants an answer starts one.
        leaked_passwords_url: "http://127.0.0.1:9".into(),
        captcha_verify_url: None,
        dns_servers: vec![],
    }
}

/// A project with a database of its own, made again each time. Two tests that run at once need
/// two names.
pub async fn app(name: &str, parts: &[Migrations]) -> Arc<App> {
    let settings = settings(name);
    let server = settings.database_url.rsplit_once('/').unwrap().0.to_owned() + "/postgres";
    let db = Db::options(&server)
        .connections(1)
        .connect()
        .await
        .expect("the test database (docs/BUILDING.md)");
    db.script(&format!("DROP DATABASE IF EXISTS \"{name}\" WITH (FORCE)")).await.unwrap();
    db.script(&format!("CREATE DATABASE \"{name}\"")).await.unwrap();
    App::open(settings, parts).await.unwrap()
}

/// A part's addresses with what the whole program puts around them.
pub fn around(app: &Arc<App>, part: Options) -> Options {
    options! { with: [part], share: [app.clone()], wrap: [identify] }
}

/// Asks a part's addresses without a network, as the whole program would.
#[derive(Clone)]
pub struct Client {
    router: ax1s_http::App,
    /// Sent as `apikey`. Empty: none.
    pub key: String,
    /// Sent as a bearer token.
    pub token: Option<String>,
    /// The address it seems to ask from.
    pub ip: String,
    /// Other headers it sends each time.
    also: Vec<(&'static str, String)>,
}

#[derive(Debug)]
pub struct Answer {
    pub status: Status,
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
    pub fn new(app: &Arc<App>, part: Options, key: &str) -> Self {
        let router = Axis::new(around(app, part)).ready().unwrap();
        Self { router, key: key.into(), token: None, ip: "203.0.113.7".into(), also: vec![] }
    }

    /// The same client as someone else.
    pub fn with(&self, key: &str, token: Option<&str>) -> Self {
        Self { key: key.into(), token: token.map(Into::into), ..self.clone() }
    }

    /// The same client, sending this header too.
    pub fn header(&self, name: &'static str, value: &str) -> Self {
        let mut same = self.clone();
        same.also.push((name, value.into()));
        same
    }

    pub async fn send(&self, mut request: Request) -> Answer {
        let headers = request.headers_mut();
        if !self.key.is_empty() {
            headers.insert("apikey", self.key.parse().unwrap());
        }
        if let Some(token) = &self.token {
            headers.insert("authorization", format!("Bearer {token}").parse().unwrap());
        }
        for (name, value) in &self.also {
            headers.insert(*name, value.parse().unwrap());
        }
        headers.insert("x-forwarded-for", self.ip.parse().unwrap());
        let response = self.router.send(request).await;
        Answer {
            status: response.status(),
            headers: response.headers().clone(),
            body: response.into_body().bytes(usize::MAX).await.unwrap().to_vec(),
        }
    }

    /// Sends JSON, or no body when `body` is null.
    pub async fn ask(&self, method: &str, path: &str, body: Value) -> Answer {
        let request = ::http::Request::builder().method(method).uri(path);
        let request = if body.is_null() {
            request.body(Body::empty())
        } else {
            request.header("content-type", "application/json").body(Body::from(body.to_string()))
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
