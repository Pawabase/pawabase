//! What goes back and forth.

use crate::Proof;
use serde::{Deserialize, Serialize};

/// What is known about a passkey.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Passkey {
    /// Its name in the store.
    #[serde(default)]
    pub id: String,
    /// Whose it is.
    pub user: String,
    /// What they call it.
    pub label: String,
    /// When it was made, in milliseconds since 1970.
    pub created: i64,
    /// When it was used last.
    pub used: Option<i64>,
    /// It moves with its owner to other devices. If not, it is gone when the device is.
    pub can_move: bool,
    /// How the browser can reach it.
    pub transports: Vec<String>,
}

#[derive(Serialize, Deserialize)]
pub(super) struct Kept {
    pub key: String,
    pub count: u32,
    #[serde(flatten)]
    pub passkey: Passkey,
}

/// Someone who came with a passkey.
#[derive(Debug, Clone)]
pub struct UsedPasskey {
    /// Who.
    pub user: String,
    /// With which.
    pub passkey: Passkey,
    /// [`Proof::Passkey`], or [`Proof::Touch`] when no finger, face or PIN was asked for.
    pub proof: Proof,
}

/// What the browser gives for a new passkey.
#[derive(Debug, Clone, Deserialize)]
pub struct NewPasskey {
    pub(super) id: String,
    pub(super) response: Made,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct Made {
    #[serde(rename = "clientDataJSON")]
    pub client: String,
    pub attestation_object: String,
    #[serde(default)]
    pub transports: Vec<String>,
}

/// What the browser gives for signing in.
#[derive(Debug, Clone, Deserialize)]
pub struct PasskeyAnswer {
    pub(super) id: String,
    pub(super) response: Signed,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub(super) struct Signed {
    #[serde(rename = "clientDataJSON")]
    pub client: String,
    pub authenticator_data: String,
    pub signature: String,
    #[serde(default)]
    pub user_handle: Option<String>,
}

impl PasskeyAnswer {
    /// The name of the passkey, in base64.
    pub fn id(&self) -> &str {
        self.id.trim_end_matches('=')
    }

    /// Whom the passkey says it was made for, when it says so.
    pub fn user(&self) -> Option<Vec<u8>> {
        let handle = self.response.user_handle.as_deref().filter(|handle| !handle.is_empty());
        // One that cannot be read is nobody's.
        handle.map(|handle| crate::secret::decode(handle).unwrap_or_default())
    }
}

/// A question that was asked, under its challenge.
#[derive(Serialize, Deserialize)]
pub(super) struct Asked {
    /// For making one, or for signing in.
    pub new: bool,
    pub user: Option<String>,
}
