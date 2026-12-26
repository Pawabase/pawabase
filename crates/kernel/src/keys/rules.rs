//! What one key may be used for, and who may call the project at all.

use chrono::{DateTime, Utc};
use serde::{Deserialize, Serialize};

use crate::{Credential, Error};

/// What one key may be used for, besides what every key of its kind may. An empty list limits
/// nothing.
pub(super) struct Rules {
    pub until: Option<DateTime<Utc>>,
    /// Addresses and ranges it may be used from.
    pub ips: Vec<String>,
    /// Requests it may be used for, such as `GET /rest/v1/*`.
    pub routes: Vec<String>,
    pub scopes: Vec<String>,
}

impl Rules {
    pub fn allows_route(&self, method: &str, path: &str) -> bool {
        self.routes.is_empty() || self.routes.iter().any(|rule| fits(rule, method, path))
    }
}

/// Whether a request is one that `rule` names: a method, if any, and an address or, with `*` at
/// the end, all below it.
fn fits(rule: &str, method: &str, path: &str) -> bool {
    let rule = rule.trim();
    let (wanted_method, wanted_path) = match rule.split_once(char::is_whitespace) {
        Some((method, path)) => (Some(method), path.trim()),
        None => (None, rule),
    };
    let method_fits =
        wanted_method.is_none_or(|wanted| wanted == "*" || wanted.eq_ignore_ascii_case(method));
    let path_fits = match wanted_path.strip_suffix('*') {
        Some(prefix) => path.starts_with(prefix) || path == prefix.trim_end_matches('/'),
        None => path == wanted_path.trim_end_matches('/'),
    };
    method_fits && path_fits
}

/// Who may call the project at all, chosen in Studio. Stored as the setting `gate`.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Gate {
    /// Where secret keys may be used from. Empty: anywhere.
    pub ip_allowlist: Vec<String>,
    pub maintenance: Maintenance,
}

/// Closing the project for a while.
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(default)]
pub struct Maintenance {
    pub enabled: bool,
    /// What callers are told. Empty: a sentence of ours.
    pub message: String,
    /// Seconds after which callers are told to try again.
    pub retry_after: u64,
    /// Whether the project's own servers may go on.
    pub allow_secret_keys: bool,
}

impl Default for Maintenance {
    fn default() -> Self {
        Self {
            enabled: false,
            message: String::new(),
            retry_after: 300,
            allow_secret_keys: true,
        }
    }
}

impl Maintenance {
    /// The 503 for someone with this key, or `None` when they may go on. Studio always may, and so
    /// may functions, which were let in already.
    pub(super) fn refuses(&self, credential: &Credential) -> Option<Error> {
        let may_go_on = match credential {
            Credential::Studio { .. } | Credential::Function { .. } => true,
            Credential::Secret { .. } => self.allow_secret_keys,
            _ => false,
        };
        if !self.enabled || may_go_on {
            return None;
        }
        let message = if self.message.is_empty() {
            "We are working on this. Try again shortly."
        } else {
            &self.message
        };
        let mut error = Error::unavailable(message).code("maintenance");
        error.retry_after = Some(self.retry_after.max(1));
        Some(error)
    }
}
