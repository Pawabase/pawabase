//! The functions process: Spin, and nothing else. It knows no database and no key, only a word for talking to Core, which made it and ends it.

use std::{path::PathBuf, sync::Arc, time::Duration};
use anyhow::{Context, Result};
use axum::{Router, body::Body, extract::{DefaultBodyLimit, State}, http::{HeaderMap, HeaderValue, StatusCode}, response::{IntoResponse, Response}, routing::post};
use bytes::Bytes;
use sandbox::{Failure, Host, Limits, Sandbox};
use serde::{Deserialize, Serialize};
use crate::wire;

/// Sent by Core on the first line of our input: an environment can be read by others.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Settings {
    pub socket: PathBuf, pub core: PathBuf, pub word: String,
    pub runner: PathBuf, pub compiled: PathBuf, pub memory: usize, pub time_ms: u64, pub at_once: usize, pub private_network: bool, pub max_answer: usize,
}
impl Settings {
    pub fn read() -> Result<Self> {
        let mut line = String::new();
        std::io::stdin().read_line(&mut line)?;
        serde_json::from_str(&line).context("the functions process is started by Pawabase itself")
    }
    fn limits(&self) -> Limits { Limits { memory: self.memory, time: Duration::from_millis(self.time_ms), at_once: self.at_once, private_network: self.private_network, max_answer: self.max_answer } }
}

/// Makes the runner ready for this machine, so the first call need not wait for it. For building an image.
pub async fn prepare(settings: &kernel::settings::Settings) -> Result<()> {
    Sandbox::load(&settings.functions.runner, &compiled(settings), Limits { at_once: 1, ..Default::default() }).await.map(drop)
}
pub(crate) fn compiled(settings: &kernel::settings::Settings) -> PathBuf { settings.data.join("runner") }

struct Process { sandbox: Sandbox, core: reqwest::Client, word: String }

/// `pawabase functions`.
pub async fn main(settings: Settings) -> Result<()> {
    // when memory runs out on Linux this goes first, not Postgres or Core
    #[cfg(target_os = "linux")]
    let _ = std::fs::write("/proc/self/oom_score_adj", "600");
    let sandbox = Sandbox::load(&settings.runner, &settings.compiled, settings.limits()).await?;
    let core = reqwest::Client::builder().unix_socket(settings.core).no_proxy().redirect(reqwest::redirect::Policy::none()).build()?;
    let listener = tokio::net::UnixListener::bind(&settings.socket)?;
    let router = Router::new().route("/run", post(run)).layer(DefaultBodyLimit::max(wire::LARGEST)).with_state(Arc::new(Process { sandbox, core, word: settings.word }));
    // our input ends when Core does, however it ends
    std::thread::spawn(|| { let _ = std::io::copy(&mut std::io::stdin(), &mut std::io::sink()); std::process::exit(0) });
    println!("ready");
    axum::serve(listener, router).await?;
    Ok(())
}

async fn run(State(process): State<Arc<Process>>, headers: HeaderMap, body: Bytes) -> Response {
    let said = |name: &str| headers.get(name).and_then(|v| v.to_str().ok());
    if !said(wire::WORD).is_some_and(|word| kernel::crypto::same(word, &process.word)) { return StatusCode::FORBIDDEN.into_response(); }
    let time = said(wire::TIME).and_then(|v| v.parse().ok()).map(Duration::from_millis);
    let (why, text) = match process.sandbox.call(body, time, Arc::new(Core(process.clone()))).await {
        Ok(answer) => {
            let (mut parts, body) = answer.into_parts();
            parts.headers.remove(wire::ENDED);
            for name in ["connection", "transfer-encoding", "content-length", "keep-alive", "upgrade"] { parts.headers.remove(name); }
            return Response::from_parts(parts, Body::from(body));
        }
        Err(Failure::Time) => ("time", String::new()),
        Err(Failure::Busy) => ("busy", String::new()),
        Err(Failure::TooLarge) => ("too_large", String::new()),
        Err(Failure::Crashed(why)) => ("crashed", why),
    };
    let mut response = text.into_response();
    response.headers_mut().insert(wire::ENDED, HeaderValue::from_static(why));
    response
}

/// What functions ask of the project goes to Core.
struct Core(Arc<Process>);
#[async_trait::async_trait]
impl Host for Core {
    async fn ask(&self, request: http::Request<Bytes>) -> http::Response<Bytes> {
        let (parts, body) = request.into_parts();
        let mut headers = parts.headers;
        for name in ["host", "connection", "transfer-encoding", "content-length"] { headers.remove(name); }
        if let Ok(word) = HeaderValue::from_str(&self.0.word) { headers.insert(wire::WORD, word); }
        let url = format!("http://core{}", parts.uri.path_and_query().map_or("/", |p| p.as_str()));
        let asked = async {
            let reply = self.0.core.request(parts.method, url).headers(headers).body(body).send().await?;
            let mut answer = http::Response::new(Bytes::new());
            *answer.status_mut() = reply.status();
            *answer.headers_mut() = reply.headers().clone();
            for name in ["connection", "transfer-encoding", "content-length"] { answer.headers_mut().remove(name); }
            *answer.body_mut() = reply.bytes().await?;
            Ok::<_, reqwest::Error>(answer)
        };
        asked.await.unwrap_or_else(|error| {
            tracing::warn!(%error, "a function could not reach the project");
            let mut answer = http::Response::new(Bytes::from_static(br#"{"error":"unreachable","message":"The project could not be reached."}"#));
            *answer.status_mut() = StatusCode::BAD_GATEWAY;
            answer.headers_mut().insert("content-type", HeaderValue::from_static("application/json"));
            answer
        })
    }
}
