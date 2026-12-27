//! The project's API keys, and the key pair its tokens are signed with.
//!
//! All of it is held in memory, so checking a request asks nobody. A change goes through
//! [`App::changed`](crate::engine::App::changed), which makes every server read it again.
//!
//! - `cloud` lets Pawabase Cloud open Studio, where the project is hosted there.
//! - `rules` says what one key may be used for, and whether the project is open at all.
//! - `store` makes keys and reads them from the database.
//! - `tokens` signs tokens and checks them.

mod cloud;
mod rules;
mod store;
mod tokens;

use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
};

use ax1s_auth::{PublicKey, SigningKey};
use serde_json::Value;

use crate::engine::{Caller, Credential, Error, Result, crypto::sha256, net, scopes};
use rules::Rules;

pub use rules::{Gate, Maintenance};
pub use tokens::issue;

/// Whom the tokens of the project's own users are for.
pub const AUDIENCE: &str = "pawabase";
/// Whom the tokens of people in Studio are for. A user's token is never good for Studio.
pub const STUDIO: &str = "pawabase-studio";

pub struct Keys {
    /// By the hash of the key: the key itself is kept nowhere.
    api: HashMap<String, (Credential, Rules)>,
    gate: Gate,
    /// The project's plain values: `$settings` in policies.
    pub values: Arc<Value>,
    /// What signs new tokens, with its name.
    signer: (String, SigningKey),
    /// What checks tokens, by name: the signer's own, and those of the last day.
    public: HashMap<String, PublicKey>,
    /// What checks the tokens Pawabase Cloud signs for Studio, by name.
    cloud: HashMap<String, PublicKey>,
    /// Sessions that were ended before their token ran out, and until when that matters.
    revoked: HashMap<String, i64>,
    /// Tokens found good, and until when. Checking a signature is the slowest thing about a small
    /// request, and the same token comes with many.
    seen: Mutex<HashMap<String, (i64, Caller)>>,
}

impl Keys {
    /// Whose key it is, once it may be used from there for that.
    ///
    /// # Errors
    ///
    /// A 401 for a key that is unknown or ran out, and a 403 for one that may not be used from
    /// this address or for this request.
    pub fn credential(&self, key: &str, ip: &str, method: &str, path: &str) -> Result<Credential> {
        let (credential, rules) = self.api.get(&sha256(key)).ok_or_else(|| {
            Error::unauthorized("This API key is not one of this project's.")
                .code("invalid_api_key")
        })?;
        if rules.until.is_some_and(|until| until < chrono::Utc::now()) {
            return Err(Error::unauthorized("This API key ran out.").code("key_expired"));
        }
        if !rules.ips.is_empty() && !net::among(ip, &rules.ips) {
            return Err(Error::forbidden("This API key cannot be used from this address.")
                .code("address_not_allowed"));
        }
        if !rules.allows_route(method, path) {
            return Err(Error::forbidden("This API key cannot be used for this address.")
                .code("route_not_allowed"));
        }
        if !scopes::allows(&rules.scopes, method, path) {
            return Err(Error::forbidden("This API key does not have the permission for this.")
                .code("scope_needed"));
        }
        let allowed = &self.gate.ip_allowlist;
        if matches!(credential, Credential::Secret { .. })
            && !allowed.is_empty()
            && !net::among(ip, allowed)
        {
            return Err(Error::forbidden("Secret keys cannot be used from this address.")
                .code("address_not_allowed"));
        }
        Ok(credential.clone())
    }

    /// Why the project is closed for now to someone with this key, or `None` when it is open.
    pub fn closed(&self, credential: &Credential) -> Option<Error> {
        self.gate.maintenance.refuses(credential)
    }
}
