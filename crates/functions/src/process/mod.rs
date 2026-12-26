//! The functions process: Spin, and nothing else.
//!
//! It knows no database and no key, only a word for talking to Core, which made it and ends it.

mod host;
mod settings;

use std::sync::Arc;
use std::time::Duration;

use anyhow::Result;
use axum::Router;
use axum::body::Body;
use axum::extract::{DefaultBodyLimit, State};
use axum::http::{HeaderMap, HeaderValue, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::post;
use bytes::Bytes;
use sandbox::Failure;
use sandbox::Sandbox;

use crate::process::host::Core;
use crate::wire;

pub(crate) use settings::compiled;
pub use settings::{Settings, prepare};

/// What every call here needs.
pub struct Process {
    pub sandbox: Sandbox,
    pub core: reqwest::Client,
    pub word: String,
}
/// `pawabase functions`: loads the runner, says "ready", and runs calls until Core goes.
pub async fn main(settings: Settings) -> Result<()> {
    kernel::crypto::choose_tls();
    // when memory runs out on Linux this goes first, not Postgres or Core
    #[cfg(target_os = "linux")]
    let _ = std::fs::write("/proc/self/oom_score_adj", "600");
    let sandbox = Sandbox::load(&settings.runner, &settings.compiled, settings.limits()).await?;
    let core = reqwest::Client::builder()
        .unix_socket(settings.core)
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .build()?;
    let listener = tokio::net::UnixListener::bind(&settings.socket)?;
    let router = Router::new()
        .route("/run", post(run))
        .layer(DefaultBodyLimit::max(wire::LARGEST))
        .with_state(Arc::new(Process {
            sandbox,
            core,
            word: settings.word,
        }));
    // our input ends when Core does, however it ends
    std::thread::spawn(|| {
        let _ = std::io::copy(&mut std::io::stdin(), &mut std::io::sink());
        std::process::exit(0)
    });
    println!("ready");
    axum::serve(listener, router).await?;
    Ok(())
}

/// Runs one packed call in a sandbox of its own.
async fn run(State(process): State<Arc<Process>>, headers: HeaderMap, body: Bytes) -> Response {
    let said = |name: &str| headers.get(name).and_then(|v| v.to_str().ok());
    if !said(wire::WORD).is_some_and(|word| kernel::crypto::same(word, &process.word)) {
        return StatusCode::FORBIDDEN.into_response();
    }
    let time = said(wire::TIME)
        .and_then(|v| v.parse().ok())
        .map(Duration::from_millis);
    let (why, text) = match process
        .sandbox
        .call(body, time, Arc::new(Core(process.clone())))
        .await
    {
        Ok(answer) => {
            let (mut parts, body) = answer.into_parts();
            parts.headers.remove(wire::ENDED);
            for name in [
                "connection",
                "transfer-encoding",
                "content-length",
                "keep-alive",
                "upgrade",
            ] {
                parts.headers.remove(name);
            }
            return Response::from_parts(parts, Body::from(body));
        }
        Err(Failure::Time) => ("time", String::new()),
        Err(Failure::Busy) => ("busy", String::new()),
        Err(Failure::TooLarge) => ("too_large", String::new()),
        Err(Failure::Crashed(why)) => ("crashed", why),
    };
    let mut response = text.into_response();
    response
        .headers_mut()
        .insert(wire::ENDED, HeaderValue::from_static(why));
    response
}
