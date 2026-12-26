//! What a provider is given, and what it gives back.

use serde::{Deserialize, Serialize};
use serde_json::Value;

/// What goes to one or more people. Fields left out fall back to the provider's own sender and
/// reply address.
#[derive(Clone, Debug, Default)]
pub struct Parcel {
    pub id: String,
    pub to: Vec<String>,
    pub subject: String,
    pub html: Option<String>,
    pub text: Option<String>,
    pub from: Option<String>,
    pub reply_to: Option<String>,
    pub cc: Vec<String>,
    pub bcc: Vec<String>,
    pub attachments: Vec<File>,
}

/// An attachment. The contents stay base64 until they are sent.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct File {
    pub filename: String,
    #[serde(default)]
    pub content_type: String,
    #[serde(default)]
    pub size: usize,
    /// base64
    pub content: String,
}

/// It was taken: the provider's id for it, what it said, and whether anybody was written to.
pub struct Taken {
    pub id: Option<String>,
    pub said: Value,
    pub sent: bool,
}
