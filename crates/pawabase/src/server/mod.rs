//! Starting, listening and stopping.
//!
//! With `TLS_LISTEN` the server answers over HTTPS itself, and what comes in over plain HTTP is
//! sent on to it. Without it the server speaks plain HTTP, for a proxy in front that does the rest.

mod health;
mod signals;
mod tls;

use std::{net::SocketAddr, sync::Arc, time::Duration};

use anyhow::{Context, Result};
use axum::{
    Router,
    extract::{Request, State},
    middleware::from_fn_with_state,
    response::{IntoResponse, Redirect, Response},
    routing::get,
};
use axum_server::Handle;
use kernel::{App, access::identify, settings::Settings};

use crate::{
    assembly,
    http::{self, pages},
    request_log::Log,
};

pub use health::health;

/// What is under way gets this long to finish when we are told to stop.
const LAST_WORDS: Duration = Duration::from_secs(10);

/// Runs Core until it is told to stop.
///
/// The order matters. The database is brought up to date first, then every part is installed, and
/// only then does anything listen or take work from the queue.
pub async fn run(settings: Settings) -> Result<()> {
    std::fs::create_dir_all(&settings.data)
        .with_context(|| format!("cannot write to {}", settings.data.display()))?;
    let app = App::open(settings, assembly::MIGRATIONS).await?;
    let log = Log::start(&app);

    // `identify` finds out who is asking before any part sees the request.
    let parts = assembly::parts(&app)
        .await?
        .layer(from_fn_with_state(app.clone(), identify));
    // Parts ask each other through this router. It has no log and no pages: what the project asks
    // itself is no traffic.
    let _ = app.router.set(
        parts
            .clone()
            .fallback(http::nothing)
            .with_state(app.clone()),
    );
    let with_pages = pages::around(parts.with_state(app.clone()), &app.settings.studio);
    let router = http::around(&app, &log, with_pages).await?;
    app.work();

    listen(&app, router).await?;
    // The last second of the log is still in memory.
    log.finish(&app).await;
    Ok(())
}

/// Answers requests until a signal to stop comes and what was under way is done.
async fn listen(app: &Arc<App>, router: Router) -> Result<()> {
    let handle: Handle<SocketAddr> = Handle::new();
    tokio::spawn({
        let handle = handle.clone();
        async move {
            signals::told_to_stop().await;
            tracing::info!("stopping");
            handle.graceful_shutdown(Some(LAST_WORDS));
        }
    });

    let settings = &app.settings;
    let plain_router = if settings.tls_listen.is_some() {
        Router::new()
            .route("/healthz", get(|| async { "ok" }))
            .fallback(to_https)
            .with_state(app.clone())
    } else {
        router.clone()
    };
    let plain = axum_server::bind(settings.listen)
        .handle(handle.clone())
        .serve(plain_router.into_make_service_with_connect_info::<SocketAddr>());
    tracing::info!(
        version = env!("CARGO_PKG_VERSION"),
        listening = %settings.listen,
        address = settings.public_url,
        "Pawabase is ready"
    );
    match settings.tls_listen {
        None => plain.await?,
        Some(address) => {
            let secure = tls::serve(settings, address, handle, router);
            tokio::try_join!(async { plain.await.map_err(anyhow::Error::from) }, secure)?;
        }
    }
    Ok(())
}

/// Sends a request that came over plain HTTP to the same address over HTTPS.
async fn to_https(State(app): State<Arc<App>>, request: Request) -> Response {
    let path = request
        .uri()
        .path_and_query()
        .map_or("/", |path| path.as_str());
    Redirect::permanent(&format!("{}{path}", app.settings.public_url)).into_response()
}
