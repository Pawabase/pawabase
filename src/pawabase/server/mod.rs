//! Starting, listening and stopping.
//!
//! With `TLS_LISTEN` the server answers over HTTPS itself, and what comes in over plain HTTP is
//! sent on to it. Without it the server speaks plain HTTP, for a proxy in front that does the rest.

mod health;
pub(crate) mod hooks;
pub(crate) mod http;
pub mod program_log;
mod signals;
mod tls;

use std::sync::Arc;

use anyhow::{Context, Result};
use ax1s_http::{Axis, Options, Redirect, Request, get, options};
use tokio::net::TcpListener;
use tokio_util::sync::CancellationToken;

use crate::{
    control::request_log::Log,
    engine::{App, access::identify, settings::Settings},
    parts,
    server::http::pages::Pages,
};

pub use health::health;

/// What is under way gets this long to finish when we are told to stop.
const LAST_WORDS: &str = "10s";

/// Runs Core until it is told to stop.
///
/// The order matters. The database is brought up to date first, then every part is installed, and
/// only then does anything listen or take work from the queue.
pub async fn run(settings: Settings) -> Result<()> {
    std::fs::create_dir_all(&settings.data)
        .with_context(|| format!("cannot write to {}", settings.data.display()))?;
    let app = App::open(settings, parts::MIGRATIONS).await?;
    let log = Log::start(&app);

    // `identify` finds out who is asking before any part sees the request.
    let parts = options! {
        with: [parts::parts(&app).await?],
        share: [app.clone()],
        wrap: [identify],
        max_body: app.settings.max_body,
    };
    // Parts ask each other through this one. It has no log and no pages: what the project asks
    // itself is no traffic.
    let inside = Options::new().with(parts.clone()).fallback(http::nothing);
    let _ = app.router.set(Axis::new(inside).ready().map_err(failed)?);
    let pages = Arc::new(Pages::open(&app.settings.studio));
    let outside = http::around(&app, &log, parts).await?.fallback(move |request: Request| {
        let pages = pages.clone();
        async move { pages.answer(request).await }
    });
    app.work();

    listen(&app, outside.drain(LAST_WORDS)).await?;
    // The last second of the log is still in memory.
    log.finish(&app).await;
    Ok(())
}

/// Answers requests until a signal to stop comes and what was under way is done.
async fn listen(app: &Arc<App>, outside: Options) -> Result<()> {
    let settings = &app.settings;
    let stop = CancellationToken::new();
    tokio::spawn({
        let stop = stop.clone();
        async move {
            signals::told_to_stop().await;
            tracing::info!("stopping");
            stop.cancel();
        }
    });

    let port = |address| async move {
        TcpListener::bind(address).await.with_context(|| format!("cannot listen on {address}"))
    };
    let plain = port(settings.listen).await?;
    tracing::info!(
        version = env!("CARGO_PKG_VERSION"),
        listening = %settings.listen,
        address = settings.public_url,
        "Pawabase is ready"
    );
    let Some(address) = settings.tls_listen else {
        return Axis::new(outside).serve_until(plain, stop.cancelled()).await.map_err(failed);
    };
    let secure = port(address).await?;
    let outside = outside.tls(tls::certificate(settings)?);
    let public = settings.public_url.clone();
    let to_https = options! {
        routes: [get("/healthz", async || "ok")],
        fallback: move |request: Request| {
            let path = request.uri().path_and_query().map_or("/", |path| path.as_str());
            let to = format!("{public}{path}");
            async move { Redirect::permanent(to) }
        },
        drain: LAST_WORDS,
    };
    tokio::try_join!(
        Axis::new(to_https).serve_until(plain, stop.cancelled()),
        Axis::new(outside).serve_until(secure, stop.cancelled()),
    )
    .map_err(failed)?;
    Ok(())
}

/// An error of the server, for `main` to print.
fn failed(error: ax1s_http::Error) -> anyhow::Error {
    anyhow::anyhow!("{error:?}")
}
