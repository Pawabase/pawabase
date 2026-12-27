//! How a sender we do not know signs.

use serde::{Deserialize, Serialize};

use crate::functions::webhooks::verify::Kind;

/// How a sender we do not know signs.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Options {
    pub header: String,
    pub algorithm: String,
    pub encoding: String,
    pub prefix: String,
    pub id_header: String,
}
impl Options {
    /// Refuses options that could never check anything.
    pub fn check(&self, kind: Kind) -> crate::engine::Result<()> {
        let bad = |what: &str| Err(crate::engine::Error::invalid(what.to_owned()));
        let header = |name: &str| {
            axum::http::HeaderName::from_bytes(name.to_ascii_lowercase().as_bytes()).is_ok()
        };
        if matches!(kind, Kind::Hmac | Kind::Token) && !header(&self.header) {
            return bad("Say which header has the signature or the token.");
        }
        if !self.id_header.is_empty() && !header(&self.id_header) {
            return bad("The header of the message's id is not a header's name.");
        }
        if !matches!(self.algorithm.as_str(), "" | "sha1" | "sha256" | "sha512") {
            return bad("The algorithm is sha256, sha512 or sha1.");
        }
        if !matches!(self.encoding.as_str(), "" | "hex" | "base64") || self.prefix.len() > 100 {
            return bad("A signature is written as hex or base64.");
        }
        Ok(())
    }
}
