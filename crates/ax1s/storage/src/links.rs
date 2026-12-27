//! Links that the app itself answers, for files in a folder or in memory.

use crate::{
    Storage,
    backend::{Sign, Signed},
};
use ax1s_core::{Error, Result};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, utf8_percent_encode};
use ring::hmac;
use serde::{Deserialize, Serialize};
use std::{
    fmt,
    sync::Arc,
    time::{SystemTime, UNIX_EPOCH},
};

/// All but what never means anything in an address.
const PART: &AsciiSet = &NON_ALPHANUMERIC.remove(b'-').remove(b'_').remove(b'.').remove(b'~');
const PATH: &AsciiSet = &PART.remove(b'/');

#[cfg(any(feature = "s3", feature = "http"))]
pub(crate) fn encode(text: &str) -> String {
    utf8_percent_encode(text, PART).to_string()
}

pub(crate) fn encode_path(text: &str) -> String {
    utf8_percent_encode(text, PATH).to_string()
}

pub(crate) struct Links {
    address: String,
    key: hmac::Key,
}

/// What a link says, and until when.
#[derive(Serialize, Deserialize)]
struct Says {
    until: u64,
    sign: Sign,
}

fn now() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).unwrap_or_default().as_secs()
}

impl Storage {
    /// For files that are not in S3: this app answers links to them. `address` is where its
    /// [`routes`](Storage::routes) are, and `key` a secret of at least 32 letters.
    pub fn links(mut self, address: &str, key: &str) -> Result<Self> {
        if key.len() < 32 {
            return Err(Error::internal(
                "The key for links needs at least 32 letters. Make one with \
                 `openssl rand -base64 32`.",
            ));
        }
        // Not the key itself, which may be used for something else as well.
        let root = hmac::Key::new(hmac::HMAC_SHA256, key.as_bytes());
        let own = hmac::sign(&root, b"ax1s-storage links");
        self.links = Some(Arc::new(Links {
            address: address.trim_end_matches('/').into(),
            key: hmac::Key::new(hmac::HMAC_SHA256, own.as_ref()),
        }));
        Ok(self)
    }
}

impl Links {
    pub fn sign(&self, sign: Sign) -> Result<Signed> {
        let path = encode_path(&sign.name);
        let says = Says { until: now().saturating_add(sign.time.as_secs()), sign };
        let says = URL_SAFE_NO_PAD.encode(serde_json::to_vec(&says)?);
        let mac = URL_SAFE_NO_PAD.encode(hmac::sign(&self.key, says.as_bytes()));
        let url = format!("{}/{path}?signed={says}.{mac}", self.address);
        Ok(Signed { url, ..Signed::default() })
    }

    /// What the link says, if it is ours and still works.
    #[cfg_attr(not(feature = "http"), allow(dead_code))]
    pub fn open(&self, path: &str, signed: &str) -> Result<Sign> {
        let wrong = || Error::forbidden("This link is not valid.").code("bad_link");
        let (says, mac) = signed.split_once('.').ok_or_else(wrong)?;
        let mac = URL_SAFE_NO_PAD.decode(mac).map_err(|_| wrong())?;
        hmac::verify(&self.key, says.as_bytes(), &mac).map_err(|_| wrong())?;
        let says = URL_SAFE_NO_PAD.decode(says).map_err(|_| wrong())?;
        let says: Says = serde_json::from_slice(&says).map_err(|_| wrong())?;
        if !path.ends_with(&format!("/{}", encode_path(&says.sign.name))) {
            return Err(wrong());
        }
        if says.until <= now() {
            return Err(Error::forbidden("This link does not work any more.").code("link_expired"));
        }
        Ok(says.sign)
    }
}

impl fmt::Debug for Links {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Links({})", self.address)
    }
}
