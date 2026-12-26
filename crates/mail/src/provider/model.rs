//! The provider as Studio sends it and sees it.

use serde::{Deserialize, Serialize};
use serde_json::Value;

use super::{config::Provider, sendly::Sendly};

/// Settings that are never shown again once they are saved.
const HIDDEN: [&str; 3] = ["password", "api_key", "webhook_secret"];

/// Stands for a stored secret. Sent back unchanged, it keeps what is stored.
pub const MASK: &str = "••••••••";

/// Which sort of provider the block describes. Left out, it is a mail server.
#[derive(Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Kind {
    Smtp,
    Sendly,
}

/// A provider as it is saved. Fields nobody sent stay out of the stored block.
#[derive(Deserialize, Serialize)]
pub struct Block {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub kind: Option<Kind>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub host: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub port: Option<u16>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub username: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub password: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub api_key: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub webhook_secret: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub from: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reply_to: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub use_ssl: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub use_tls: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub suppress: Option<bool>,
}

/// What a connection test is given: values typed just now, or the names of secrets that hold them.
#[derive(Deserialize)]
pub struct Try {
    #[serde(default)]
    pub provider: String,
    #[serde(default)]
    pub host: String,
    pub port: Option<u16>,
    pub username: Option<String>,
    pub password: Option<String>,
    pub password_secret: Option<String>,
    pub api_key: Option<String>,
    pub api_key_secret: Option<String>,
    pub use_ssl: Option<bool>,
    pub use_tls: Option<bool>,
}

impl Provider {
    /// The saved provider with its secrets masked. References to secrets are shown as they are: a
    /// name gives nothing away.
    pub fn shown(&self) -> Value {
        // some services take one token as both name and password
        let password = self.saved.get("password").cloned().unwrap_or_default();
        Value::Object(
            self.saved
                .iter()
                .map(|(k, v)| {
                    let hide = v
                        .as_str()
                        .is_some_and(|t| !t.is_empty() && !t.starts_with("secret://"))
                        && (HIDDEN.contains(&k.as_str()) || k == "username" && *v == password);
                    (k.clone(), if hide { MASK.into() } else { v.clone() })
                })
                .collect(),
        )
    }
}
