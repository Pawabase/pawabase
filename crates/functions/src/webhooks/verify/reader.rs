//! Reading a message while its signature is checked.

use axum::http::HeaderMap;
use hmac::Hmac;
use serde_json::Value;
use sha2::Sha256;

use crate::webhooks::signing::hmac;

/// How far off a message's own time may be, in seconds.
const LATE: i64 = 300;

/// Said when a signature is there and is not the right one.
pub const WRONG: &str = "Its signature does not fit the secret.";

/// A message as it came, and the secret it should be signed with.
pub struct Reader<'a> {
    pub headers: &'a HeaderMap,
    pub body: &'a [u8],
    pub secret: &'a str,
    /// Now, in seconds.
    pub now: i64,
    /// The body as data.
    pub data: Value,
}

impl<'a> Reader<'a> {
    /// A header, unless it is empty.
    pub fn said(&self, name: &str) -> Option<&'a str> {
        self.headers
            .get(name)
            .and_then(|value| value.to_str().ok())
            .map(str::trim)
            .filter(|value| !value.is_empty())
    }

    /// A header the check cannot do without.
    pub fn need(&self, name: &str) -> Result<&'a str, String> {
        self.said(name)
            .ok_or_else(|| format!("It came without the {name} header."))
    }

    /// Reads the time a message was signed at, and refuses one that is too far off.
    pub fn recent(&self, text: &str) -> Result<i64, String> {
        match text.parse::<i64>() {
            Err(_) => Err("Its time is not a number.".to_owned()),
            Ok(at) if self.now.saturating_sub(at).saturating_abs() > LATE => {
                Err("It was signed more than five minutes ago.".to_owned())
            }
            Ok(at) => Ok(at),
        }
    }

    /// The usual signature: HMAC with SHA-256, over some parts.
    pub fn sha256(&self, parts: &[&[u8]]) -> Vec<u8> {
        hmac::<Hmac<Sha256>>(self.secret.as_bytes(), parts)
    }

    /// A text of the body, by its path in the JSON.
    pub fn text(&self, path: &str) -> Option<String> {
        self.data
            .pointer(path)
            .and_then(Value::as_str)
            .map(str::to_owned)
    }

    /// What senders without a header or a rule for it most often call a message's kind.
    pub fn usual_kind(&self) -> Option<String> {
        self.text("/type").or_else(|| self.text("/event"))
    }
}

/// Refuses a signature that is not the right one.
pub fn fits(yes: bool) -> Result<(), String> {
    if yes { Ok(()) } else { Err(WRONG.to_owned()) }
}
