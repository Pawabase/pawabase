//! Encryption, when the address asks for it or the server offers it.

use crate::Result;

#[cfg(not(feature = "tls"))]
mod chosen {
    pub type Tls = tokio_postgres::NoTls;

    pub fn read(url: &str) -> crate::Result<(String, Tls)> {
        Ok((url.to_owned(), tokio_postgres::NoTls))
    }
}

#[cfg(feature = "tls")]
mod chosen {
    use ax1s_core::OrError;
    use rustls::{
        ClientConfig, RootCertStore,
        pki_types::{CertificateDer, pem::PemObject},
    };

    pub type Tls = tokio_postgres_rustls::MakeRustlsConnect;

    /// `tokio-postgres` does not know `verify-full` and `sslrootcert`. A certificate is always
    /// checked here, so every mode that asks for more than `require` is `require`.
    pub fn read(url: &str) -> crate::Result<(String, Tls)> {
        let mut roots = RootCertStore::empty();
        roots.extend(webpki_roots::TLS_SERVER_ROOTS.iter().cloned());

        let (address, query) = url.split_once('?').unwrap_or((url, ""));
        let mut settings = Vec::new();
        for setting in query.split('&').filter(|setting| !setting.is_empty()) {
            match setting.split_once('=') {
                Some(("sslmode", "verify-full" | "verify-ca")) => settings.push("sslmode=require"),
                Some(("sslrootcert", path)) => {
                    let problem = "The file of sslrootcert cannot be read.";
                    for certificate in
                        CertificateDer::pem_file_iter(path).or_invalid(problem)?
                    {
                        roots.add(certificate.or_invalid(problem)?)?;
                    }
                }
                _ => settings.push(setting),
            }
        }
        let url = match settings.is_empty() {
            true => address.to_owned(),
            false => format!("{address}?{}", settings.join("&")),
        };
        #[allow(deprecated)] // `ring` builds everywhere without other tools.
        let provider = rustls::crypto::ring::default_provider().into();
        let config = ClientConfig::builder_with_provider(provider)
            .with_safe_default_protocol_versions()?
            .with_root_certificates(roots)
            .with_no_client_auth();
        Ok((url, tokio_postgres_rustls::MakeRustlsConnect::new(config)))
    }
}

pub use chosen::Tls;

pub fn read(url: &str) -> Result<(String, Tls)> {
    chosen::read(url)
}
