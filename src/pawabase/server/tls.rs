//! The certificate to answer HTTPS with.

use anyhow::{Result, ensure};
use ax1s_http::Tls;

use crate::engine::settings::Settings;

/// `TLS_CERT` and `TLS_KEY` are used when both are there. Otherwise `TLS_DOMAINS` says which
/// certificate to fetch; it is kept in the data folder and renewed before it runs out.
pub fn certificate(settings: &Settings) -> Result<Tls> {
    if let (Some(certificate), Some(key)) = (&settings.tls_cert, &settings.tls_key) {
        return Tls::files(certificate, key).map_err(super::failed);
    }
    ensure!(
        !settings.tls_domains.is_empty(),
        "TLS_LISTEN needs TLS_CERT and TLS_KEY, or TLS_DOMAINS to fetch a certificate for"
    );
    Ok(Tls::domains(settings.tls_domains.clone(), settings.data.join("certificates")))
}
