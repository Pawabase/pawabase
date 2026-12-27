//! What a link allows, and the signature that makes it true.

use crate::engine::{Error, Result, crypto::same};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use chrono::Utc;
use hmac::{Hmac, Mac};
use serde::{Deserialize, Serialize};
use sha2::Sha256;

use crate::files::{objects::names, state::Files};

/// What a link allows. The names are one letter because they are in every address.
#[derive(Serialize, Deserialize, Default)]
pub(crate) struct Grant {
    /// Until when, in unix seconds.
    pub(crate) e: i64,
    /// The most bytes, for an upload. Exactly how many, for one straight to the store.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) m: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) t: Option<String>,
    /// Whose file it will be.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) o: Option<String>,
    /// The file it may replace: the one that was there when the link was made. `*` is any.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) r: Option<String>,
    /// Where the bytes went, when they went straight to the store.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) b: Option<String>,
}

/// The key links are signed with, made of the project's secret. Its own words are mixed in, so
/// that no signature made elsewhere with that secret is ever a link.
pub fn derive_link_key(secret: &str) -> [u8; 32] {
    let mut mac = Hmac::<Sha256>::new_from_slice(secret.as_bytes()).expect("any length is a key");
    mac.update(b"pawabase files: links v1");
    mac.finalize().into_bytes().into()
}

impl Files {
    /// Signs what the link says together with what it is for.
    pub(crate) fn signature(&self, method: &str, bucket: &str, name: &str, grant: &str) -> String {
        let mut mac = Hmac::<Sha256>::new_from_slice(&self.link_key).expect("any length is a key");
        // none of these can have a line break in it
        mac.update(format!("v1\n{method}\n{bucket}\n{name}\n{grant}").as_bytes());
        URL_SAFE_NO_PAD.encode(mac.finalize().into_bytes())
    }

    /// The part of a link that carries its permission: what it allows, and the signature.
    pub(crate) fn token(&self, method: &str, bucket: &str, name: &str, grant: &Grant) -> String {
        let grant = URL_SAFE_NO_PAD.encode(serde_json::to_vec(grant).unwrap_or_default());
        let signature = self.signature(method, bucket, name, &grant);
        format!("{grant}.{signature}")
    }

    /// Reads a link used for this method, bucket and name. Refuses one that was signed for
    /// anything else, or has run out.
    pub(crate) fn granted(
        &self,
        method: &str,
        bucket: &str,
        name: &str,
        token: &str,
    ) -> Result<Grant> {
        let wrong = || Error::forbidden("This link does not allow that.").code("link_invalid");
        names::check_file_name(name)?;
        let (grant, signature) = token.split_once('.').ok_or_else(wrong)?;
        if !same(&self.signature(method, bucket, name, grant), signature) {
            return Err(wrong());
        }
        let grant: Grant =
            serde_json::from_slice(&URL_SAFE_NO_PAD.decode(grant).map_err(|_| wrong())?)
                .map_err(|_| wrong())?;
        if grant.e <= Utc::now().timestamp() {
            return Err(Error::forbidden("This link has expired.").code("link_expired"));
        }
        Ok(grant)
    }

    /// The address a link is handed out as.
    pub(crate) fn link(&self, what: &str, bucket: &str, name: &str, token: &str) -> String {
        format!(
            "{}/storage/v1/{what}/{bucket}/{}?token={token}",
            self.app.settings.public_url,
            names::encode_path(name)
        )
    }
}
