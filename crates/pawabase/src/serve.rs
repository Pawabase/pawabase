//! Starting, listening and stopping.

use std::{net::SocketAddr, sync::Arc, time::Duration};
use anyhow::{Context, Result};
use axum::{Router, extract::{Request, State}, middleware::from_fn_with_state, response::{IntoResponse, Redirect, Response}};
use axum_server::{Handle, tls_rustls::RustlsConfig};
use futures::StreamExt;
use kernel::{App, access::identify, settings::Settings};
use rustls_acme::{AcmeConfig, caches::DirCache};
use crate::{edge, log::Log, pages};

/// What is under way gets this long to finish when we are told to stop.
const LAST_WORDS: Duration = Duration::from_secs(10);

pub async fn run(settings: Settings) -> Result<()> {
    std::fs::create_dir_all(&settings.data).with_context(|| format!("cannot write to {}", settings.data.display()))?;
    let app = App::open(settings, crate::MIGRATIONS).await?;
    let log = Log::start(&app);
    let parts = crate::parts(&app).await?.layer(from_fn_with_state(app.clone(), identify));
    let _ = app.router.set(parts.clone().fallback(edge::nothing).with_state(app.clone()));
    let router = edge::around(&app, &log, pages::around(parts.with_state(app.clone()), &app.settings.studio)).await?;
    app.work();

    let handle: Handle<SocketAddr> = Handle::new();
    tokio::spawn({ let handle = handle.clone(); async move { stopping().await; tracing::info!("stopping"); handle.graceful_shutdown(Some(LAST_WORDS)); } });
    let s = &app.settings;
    let secure = s.tls_listen.is_some();
    let plain = if secure { Router::new().route("/healthz", axum::routing::get(|| async { "ok" })).fallback(to_https).with_state(app.clone()) } else { router.clone() };
    let plain = axum_server::bind(s.listen).handle(handle.clone()).serve(plain.into_make_service_with_connect_info::<SocketAddr>());
    tracing::info!(version = env!("CARGO_PKG_VERSION"), listening = %s.listen, address = s.public_url, "Pawabase is ready");
    match s.tls_listen {
        None => plain.await?,
        Some(at) => {
            let service = router.into_make_service_with_connect_info::<SocketAddr>();
            let secure = axum_server::bind(at).handle(handle.clone());
            if let (Some(cert), Some(key)) = (&s.tls_cert, &s.tls_key) {
                let config = RustlsConfig::from_pem_file(cert, key).await.context("the certificate")?;
                // renewed by someone else: look for a new one now and then
                tokio::spawn({ let (config, cert, key) = (config.clone(), cert.clone(), key.clone()); async move { loop { tokio::time::sleep(Duration::from_secs(3600)).await; if let Err(error) = config.reload_from_pem_file(&cert, &key).await { tracing::error!(%error, "the certificate could not be read again"); } } } });
                tokio::try_join!(plain, secure.acceptor(axum_server::tls_rustls::RustlsAcceptor::new(config)).serve(service))?;
            } else {
                anyhow::ensure!(!s.tls_domains.is_empty(), "TLS_LISTEN needs TLS_CERT and TLS_KEY, or TLS_DOMAINS to fetch a certificate for");
                let mut state = AcmeConfig::new(s.tls_domains.clone()).cache(DirCache::new(s.data.join("certificates"))).directory_lets_encrypt(true).state();
                let acceptor = state.axum_acceptor(state.default_rustls_config());
                tokio::spawn(async move { while let Some(news) = state.next().await { match news { Ok(what) => tracing::info!(?what, "certificate"), Err(error) => tracing::error!(%error, "certificate") } } });
                tokio::try_join!(plain, secure.acceptor(acceptor).serve(service))?;
            }
        }
    }
    log.finish(&app).await;
    Ok(())
}
async fn to_https(State(app): State<Arc<App>>, request: Request) -> Response {
    Redirect::permanent(&format!("{}{}", app.settings.public_url, request.uri().path_and_query().map_or("/", |p| p.as_str()))).into_response()
}
async fn stopping() {
    #[cfg(unix)]
    {
        use tokio::signal::unix::{SignalKind, signal};
        let Ok(mut term) = signal(SignalKind::terminate()) else { return std::future::pending().await };
        tokio::select! { _ = tokio::signal::ctrl_c() => {} _ = term.recv() => {} }
    }
    #[cfg(not(unix))]
    let _ = tokio::signal::ctrl_c().await;
}
/// For a container's health check: no other program is needed in the image.
pub async fn health(settings: &Settings) -> Result<()> {
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    let ask = async {
        let mut line = tokio::net::TcpStream::connect(("127.0.0.1", settings.listen.port())).await?;
        line.write_all(b"GET /healthz HTTP/1.1\r\nhost: localhost\r\nconnection: close\r\n\r\n").await?;
        let mut answer = String::new();
        line.read_to_string(&mut answer).await?;
        anyhow::ensure!(answer.starts_with("HTTP/1.1 200"), "not ready");
        Ok(())
    };
    tokio::time::timeout(Duration::from_secs(3), ask).await?
}
