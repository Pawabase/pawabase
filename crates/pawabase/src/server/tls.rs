//! Answering over HTTPS, with a certificate from files or one fetched from Let's Encrypt.

use std::{net::SocketAddr, path::PathBuf, time::Duration};

use anyhow::{Context, Result, ensure};
use axum::Router;
use axum_server::{
    Handle,
    tls_rustls::{RustlsAcceptor, RustlsConfig},
};
use futures::StreamExt;
use kernel::settings::Settings;
use rustls_acme::{AcmeConfig, caches::DirCache};

/// How often the certificate's files are read again.
const LOOK_AGAIN: Duration = Duration::from_secs(3600);

/// Listens at `address` until `handle` says to stop.
///
/// `TLS_CERT` and `TLS_KEY` are used when both are there. Otherwise `TLS_DOMAINS` says which
/// certificate to fetch; it is kept in the data folder and renewed before it runs out.
pub async fn serve(
    settings: &Settings,
    address: SocketAddr,
    handle: Handle<SocketAddr>,
    router: Router,
) -> Result<()> {
    let service = router.into_make_service_with_connect_info::<SocketAddr>();
    let server = axum_server::bind(address).handle(handle);

    if let (Some(certificate), Some(key)) = (&settings.tls_cert, &settings.tls_key) {
        let config = RustlsConfig::from_pem_file(certificate, key)
            .await
            .context("the certificate")?;
        follow(config.clone(), certificate.clone(), key.clone());
        server
            .acceptor(RustlsAcceptor::new(config))
            .serve(service)
            .await?;
        return Ok(());
    }

    ensure!(
        !settings.tls_domains.is_empty(),
        "TLS_LISTEN needs TLS_CERT and TLS_KEY, or TLS_DOMAINS to fetch a certificate for"
    );
    let mut state = AcmeConfig::new(settings.tls_domains.clone())
        .cache(DirCache::new(settings.data.join("certificates")))
        .directory_lets_encrypt(true)
        .state();
    let acceptor = state.axum_acceptor(state.default_rustls_config());
    // Fetching and renewing only goes on while somebody asks `state` for its news.
    tokio::spawn(async move {
        while let Some(news) = state.next().await {
            match news {
                Ok(what) => tracing::info!(?what, "certificate"),
                Err(error) => tracing::error!(%error, "certificate"),
            }
        }
    });
    server.acceptor(acceptor).serve(service).await?;
    Ok(())
}

/// Reads the certificate again now and then: another program renews it.
fn follow(config: RustlsConfig, certificate: PathBuf, key: PathBuf) {
    tokio::spawn(async move {
        loop {
            tokio::time::sleep(LOOK_AGAIN).await;
            if let Err(error) = config.reload_from_pem_file(&certificate, &key).await {
                tracing::error!(%error, "the certificate could not be read again");
            }
        }
    });
}
