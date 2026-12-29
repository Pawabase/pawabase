//! The documents people accept, and who accepted which version.
//!
//! What someone accepted is in their `app_metadata.consent`, which only the server writes. Whoever
//! came in another way than the sign-up form, or accepted an older version, is told
//! `terms_due: true` with their profile, and an app can ask them then.

use chrono::Utc;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

use crate::auth::{service::unprocessable, users::User};
use crate::engine::Error;

/// One document.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Document {
    pub key: String,
    pub label: String,
    pub url: String,
    #[serde(default)]
    pub required: bool,
}

/// All of them, and which version they are in now.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Terms {
    pub documents: Vec<Document>,
    /// Changing it asks everyone again.
    pub version: String,
    /// A sentence to show beside them.
    pub notice: String,
}

impl Terms {
    /// What is wrong with them, if anything.
    pub fn problem(&self) -> Option<String> {
        if self.documents.len() > 8 {
            return Some("at most 8 documents".into());
        }
        if self.version.chars().count() > 40 || self.notice.chars().count() > 300 {
            return Some("the version has at most 40 characters, the notice 300".into());
        }
        for (at, document) in self.documents.iter().enumerate() {
            let Document { key, label, url, .. } = document;
            if key.is_empty()
                || key.len() > 32
                || !key.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
                || self.documents[..at].iter().any(|d| d.key == *key)
            {
                return Some("each document has a key of its own, in small letters".into());
            }
            if label.trim().is_empty() || label.chars().count() > 60 {
                return Some(format!("{key} needs a name of up to 60 characters"));
            }
            if url.len() > 2000
                || !url::Url::parse(url).is_ok_and(|u| matches!(u.scheme(), "https" | "http"))
            {
                return Some(format!("{key} needs a web address"));
            }
        }
        None
    }

    fn required(&self) -> impl Iterator<Item = &Document> {
        self.documents.iter().filter(|d| d.required)
    }

    /// Refuses a sign-up that did not accept what has to be.
    pub fn check(&self, accepted: bool) -> Result<(), Error> {
        if accepted || self.required().next().is_none() {
            return Ok(());
        }
        Err(unprocessable("Accept the terms to create an account: send accepted_terms.")
            .code("terms_not_accepted")
            .details(json!(self.documents)))
    }

    /// What someone who accepts now has accepted. Nothing when nothing has to be.
    pub fn consent(&self) -> Option<Value> {
        let documents: Vec<Value> =
            self.required().map(|d| json!({"key": d.key, "url": d.url})).collect();
        (!documents.is_empty()).then(
            || json!({"version": self.version, "accepted_at": Utc::now(), "documents": documents}),
        )
    }

    /// The same as `app_metadata` for a new account.
    pub fn accepted(&self) -> Value {
        self.consent().map_or_else(|| json!({}), |consent| json!({"consent": consent}))
    }

    /// Whether someone still has to accept them as they are now.
    pub fn due(&self, user: &User) -> bool {
        let given = &user.app_metadata["consent"];
        let has = |key: &str| {
            given["documents"].as_array().is_some_and(|all| all.iter().any(|d| d["key"] == *key))
        };
        !user.anonymous
            && self.required().any(|d| given["version"] != *self.version || !has(&d.key))
    }
}
