//! What an admin says about a provider, and whether it can work.

use kernel::Result;
use serde::{Deserialize, Serialize};
use serde_json::Value;

use crate::service::{Svc, unprocessable};

/// What some providers need besides a client id and a secret.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Options {
    /// OpenID Connect: whose accounts these are.
    pub issuer: Option<String>,
    /// Microsoft: common, organizations, consumers, or one directory's id.
    pub tenant: Option<String>,
    /// Apple.
    pub team_id: Option<String>,
    pub key_id: Option<String>,
    /// Believe this provider's addresses although it does not say they are confirmed. Only for a
    /// directory of your own.
    pub trust_email: bool,
}

/// The providers whose addresses we know. Every other name is one that speaks OpenID Connect.
pub const KNOWN: [&str; 5] = ["google", "github", "microsoft", "discord", "apple"];

/// What an admin says about a provider.
#[derive(Deserialize)]
pub struct Said {
    pub client_id: Option<String>,
    /// For Apple, the private key it gave.
    pub client_secret: Option<String>,
    pub enabled: Option<bool>,
    pub scopes: Option<Vec<String>>,
    #[serde(flatten)]
    pub options: serde_json::Map<String, Value>,
}

/// Checks what was said against what is there, and gives back what to keep.
pub fn check(svc: &Svc, name: &str, options: Value, has_secret: bool) -> Result<Options> {
    if name.is_empty()
        || name.len() > 40
        || !name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
    {
        return Err(unprocessable(
            "A provider's name is lowercase letters, digits and dashes.",
        ));
    }
    let options: Options = serde_json::from_value(options)
        .map_err(|e| unprocessable(format!("That is not something a provider has: {e}.")))?;
    if !has_secret {
        return Err(unprocessable("client_secret is needed."));
    }
    if let Some(tenant) = &options.tenant
        && !matches!(tenant.as_str(), "common" | "organizations" | "consumers")
        && uuid::Uuid::parse_str(tenant).is_err()
    {
        return Err(unprocessable(
            "tenant is common, organizations, consumers, or a directory's id.",
        ));
    }
    if name == "apple" && (options.team_id.is_none() || options.key_id.is_none()) {
        return Err(unprocessable(
            "Apple needs team_id, key_id, and its private key as client_secret.",
        ));
    }
    if !KNOWN.contains(&name) {
        let issuer = options.issuer.as_deref().ok_or_else(|| {
            unprocessable("Say the provider's issuer: the address its sign-in belongs to.")
        })?;
        kernel::net::check(issuer, svc.app.settings.functions.private_network)?;
    }
    Ok(options)
}
