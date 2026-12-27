//! HTTPS, with a certificate from files or one that is fetched.

use crate::{OrError, Result};
use parking_lot::RwLock;
use rustls::{
    ServerConfig,
    pki_types::{CertificateDer, PrivateKeyDer, pem::PemObject},
};
use std::{
    fmt, io,
    path::{Path, PathBuf},
    sync::Arc,
    time::Duration,
};
use tokio::io::{AsyncRead, AsyncWrite};
use tokio_rustls::{TlsAcceptor, server::TlsStream};

/// A connection that has not said hello after this long is let go.
const HELLO: Duration = Duration::from_secs(10);
/// How often files are looked at again: another program renews them.
const LOOK_AGAIN: Duration = Duration::from_secs(3600);

/// Lets the app speak HTTPS.
///
/// ```no_run
/// use ax1s_http::{Axis, Result, Tls, get, options};
///
/// #[tokio::main]
/// async fn main() -> Result {
///     Axis::new(options! {
///         routes: [get("/", async || "Hello")],
///         tls: Tls::files("cert.pem", "key.pem")?,
///     })
///     .listen("0.0.0.0:443")
///     .await
/// }
/// ```
#[derive(Clone)]
pub struct Tls {
    config: Arc<RwLock<Arc<ServerConfig>>>,
}

impl Tls {
    /// With a certificate and its key in PEM files. They are read again every hour, so that a
    /// renewed one is used without a restart.
    pub fn files(certificate: impl Into<PathBuf>, key: impl Into<PathBuf>) -> Result<Self> {
        let (certificate, key) = (certificate.into(), key.into());
        let tls = Self::with(read(&certificate, &key)?);
        let config = Arc::downgrade(&tls.config);
        if let Ok(runtime) = tokio::runtime::Handle::try_current() {
            runtime.spawn(async move {
                loop {
                    tokio::time::sleep(LOOK_AGAIN).await;
                    let Some(config) = config.upgrade() else { return };
                    match read(&certificate, &key) {
                        Ok(new) => *config.write() = Arc::new(new),
                        Err(error) => tracing::error!("cannot read the certificate: {error:?}"),
                    }
                }
            });
        }
        Ok(tls)
    }

    /// With certificates for these names, fetched from Let's Encrypt and renewed in time. They
    /// are kept in `folder`. The names have to lead to this app, on port 443.
    #[cfg(feature = "acme")]
    pub fn domains<T: Into<String>>(
        names: impl IntoIterator<Item = T>,
        folder: impl Into<PathBuf>,
    ) -> Self {
        use futures_util::StreamExt;
        use rustls_acme::{AcmeConfig, acme::ACME_TLS_ALPN_NAME, caches::DirCache};

        let names: Vec<String> = names.into_iter().map(Into::into).collect();
        let mut state = AcmeConfig::new(names)
            .cache(DirCache::new(folder.into()))
            .directory_lets_encrypt(true)
            .state();
        let mut config =
            ServerConfig::builder().with_no_client_auth().with_cert_resolver(state.resolver());
        config.alpn_protocols = protocols();
        // Let's Encrypt asks for this one to see whether the name is ours.
        config.alpn_protocols.push(ACME_TLS_ALPN_NAME.to_vec());
        // Fetching goes on only while somebody asks for news.
        tokio::spawn(async move {
            while let Some(news) = state.next().await {
                match news {
                    Ok(news) => tracing::info!("certificate: {news:?}"),
                    Err(error) => tracing::error!("certificate: {error:?}"),
                }
            }
        });
        Self::with(config)
    }

    /// With settings of your own for `rustls`.
    pub fn with(config: ServerConfig) -> Self {
        Self { config: Arc::new(RwLock::new(Arc::new(config))) }
    }

    pub(crate) async fn accept<Io>(&self, io: Io) -> io::Result<TlsStream<Io>>
    where
        Io: AsyncRead + AsyncWrite + Unpin,
    {
        let acceptor = TlsAcceptor::from(self.config.read().clone());
        tokio::time::timeout(HELLO, acceptor.accept(io)).await?
    }
}

fn protocols() -> Vec<Vec<u8>> {
    vec![b"h2".to_vec(), b"http/1.1".to_vec()]
}

fn read(certificate: &Path, key: &Path) -> Result<ServerConfig> {
    let bad = |path: &Path| format!("`{}` is not a PEM file we can use.", path.display());
    let chain = CertificateDer::pem_file_iter(certificate)
        .and_then(Iterator::collect::<std::result::Result<Vec<_>, _>>)
        .or_invalid(bad(certificate))?;
    let key_read = PrivateKeyDer::from_pem_file(key).or_invalid(bad(key))?;
    let mut config = ServerConfig::builder()
        .with_no_client_auth()
        .with_single_cert(chain, key_read)
        .or_invalid("The certificate and the key do not belong together.")?;
    config.alpn_protocols = protocols();
    Ok(config)
}

impl fmt::Debug for Tls {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Tls")
    }
}
