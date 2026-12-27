//! A message: what a caller sends us, and what we keep once it is complete.

use chrono::{DateTime, Utc};
use serde::Deserialize;
use serde_json::Value;

use crate::mail::provider::{File, Parcel};

/// One address or several: both are common in what callers write.
#[derive(Deserialize)]
#[serde(untagged)]
pub enum To {
    One(String),
    Many(Vec<String>),
}

/// The body of a request to send.
///
/// Either a `template` with its `data`, or a `text` and/or `html` of its own. A subject or body
/// given next to a template wins over the template's.
#[derive(Deserialize)]
pub struct Body {
    pub to: To,
    #[serde(default)]
    pub cc: Vec<String>,
    #[serde(default)]
    pub bcc: Vec<String>,
    #[serde(default)]
    pub subject: Option<String>,
    pub html: Option<String>,
    pub text: Option<String>,
    pub template: Option<String>,
    #[serde(default)]
    pub data: Option<Value>,
    pub from_email: Option<String>,
    pub reply_to: Option<String>,
    #[serde(default)]
    pub attachments: Vec<File>,
    pub scheduled_at: Option<DateTime<Utc>>,
    pub source: Option<String>,
}

/// A complete message, with its template filled in. Its id doubles as the key that keeps a provider
/// from sending it twice.
#[derive(Default)]
pub struct Message {
    pub parcel: Parcel,
    pub template: Option<String>,
    pub source: String,
    pub data: Option<Value>,
    pub retry_of: Option<String>,
}

/// The text without surrounding spaces, or nothing when it is empty.
pub fn some(v: Option<String>) -> Option<String> {
    v.map(|v| v.trim().to_owned()).filter(|v| !v.is_empty())
}
