//! OpenID Connect: where a provider's addresses are, its keys, and whether an id_token is what it
//! says.
//!
//! Documents and keys are kept in memory. Every address is checked first, because an admin's
//! setting must not make this server ask things inside its own network.

use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};

use crate::engine::{crypto::same, net, settings::Settings};
use ax1s_auth::{PublicKey, SignedToken};
use serde::Deserialize;
use serde_json::{Map, Value};

/// How long documents and keys are kept.
const KEPT: Duration = Duration::from_secs(3600);

/// An unknown key makes us look again, but not more often than this.
const AGAIN: Duration = Duration::from_secs(60);

/// The largest answer that is read.
const MOST_BYTES: usize = 1 << 20;

/// How many of each are kept, before all are let go.
const MOST_KEPT: usize = 200;

/// What a provider is asked, and why it did not work, for the log: the person is only told that it
/// did not.
pub type Asked<T> = Result<T, String>;

/// A provider's keys, with their names.
type Keys = Vec<(Option<String>, PublicKey)>;

/// How far clocks may be apart, in seconds.
const APART: f64 = 60.0;

/// What a provider says about itself, as far as we need it.
#[derive(Clone, Debug, Deserialize)]
pub struct Document {
    pub issuer: String,
    pub authorization_endpoint: String,
    pub token_endpoint: String,
    pub jwks_uri: String,
    #[serde(default)]
    pub token_endpoint_auth_methods_supported: Option<Vec<String>>,
}

/// What providers said, and the client that asks them.
pub struct Discovery {
    http: reqwest::Client,
    private: bool,
    documents: Mutex<HashMap<String, (Instant, Document)>>,
    keys: Mutex<HashMap<String, (Instant, Arc<Keys>)>>,
}

impl Discovery {
    /// With nothing kept yet.
    pub fn new(settings: &Settings) -> Self {
        let private = settings.functions.private_network;
        Self {
            http: net::public_client(private, Duration::from_secs(10)),
            private,
            documents: Mutex::default(),
            keys: Mutex::default(),
        }
    }

    /// Asks an address and reads a JSON object, of a size that makes sense.
    pub async fn ask(
        &self,
        build: impl FnOnce(&reqwest::Client, reqwest::Url) -> reqwest::RequestBuilder,
        url: &str,
    ) -> Asked<Value> {
        let url = net::check(url, self.private).map_err(|e| e.message)?;
        let host = url.host_str().unwrap_or_default().to_owned();
        let mut response = build(&self.http, url)
            .header("accept", "application/json")
            .send()
            .await
            .map_err(|e| format!("{host} did not answer: {}", e.without_url()))?;
        let status = response.status();
        let mut body = Vec::new();
        while let Some(part) = response
            .chunk()
            .await
            .map_err(|e| format!("{host} stopped answering: {}", e.without_url()))?
        {
            if body.len() + part.len() > MOST_BYTES {
                return Err(format!("{host} answered with too much"));
            }
            body.extend_from_slice(&part);
        }
        let value: Value = serde_json::from_slice(&body)
            .map_err(|_| format!("{host} answered {status} and no JSON"))?;
        if !status.is_success() || value.get("error").is_some_and(|e| !e.is_null()) {
            return Err(format!(
                "{host} answered {status}: {}",
                value
                    .get("error")
                    .and_then(Value::as_str)
                    .unwrap_or("no reason")
                    .chars()
                    .take(100)
                    .collect::<String>()
            ));
        }
        Ok(value)
    }

    /// A provider's discovery document. It must name the issuer it was asked for.
    pub async fn document(&self, issuer: &str) -> Asked<Document> {
        if let Some((at, held)) =
            self.documents.lock().unwrap_or_else(|e| e.into_inner()).get(issuer)
            && at.elapsed() < KEPT
        {
            return Ok(held.clone());
        }
        let found = self
            .ask(
                |http, url| http.get(url),
                &format!("{}/.well-known/openid-configuration", issuer.trim_end_matches('/')),
            )
            .await?;
        let document: Document = serde_json::from_value(found)
            .map_err(|e| format!("its discovery document cannot be read: {e}"))?;
        if document.issuer.trim_end_matches('/') != issuer.trim_end_matches('/') {
            return Err("its discovery document names another issuer".into());
        }
        let mut held = self.documents.lock().unwrap_or_else(|e| e.into_inner());
        if held.len() >= MOST_KEPT {
            held.clear();
        }
        held.insert(issuer.to_owned(), (Instant::now(), document.clone()));
        Ok(document)
    }

    /// A provider's keys. When the one we need is not among those kept, they are read again.
    async fn keys(&self, uri: &str, kid: Option<&str>) -> Asked<Arc<Keys>> {
        if let Some((at, held)) = self.keys.lock().unwrap_or_else(|e| e.into_inner()).get(uri) {
            let known = kid.is_none_or(|_| held.iter().any(|(name, _)| name.as_deref() == kid));
            if at.elapsed() < if known { KEPT } else { AGAIN } {
                return Ok(held.clone());
            }
        }
        let found = self.ask(|http, url| http.get(url), uri).await?;
        let list = found.get("keys").and_then(Value::as_array).ok_or("its keys cannot be read")?;
        // one key of a kind we do not know must not spoil the others
        let set: Arc<Keys> = Arc::new(
            list.iter()
                .filter_map(|key| {
                    let name = key.get("kid").and_then(Value::as_str).map(str::to_owned);
                    Some((name, PublicKey::from_jwk(key)?))
                })
                .collect(),
        );
        let mut held = self.keys.lock().unwrap_or_else(|e| e.into_inner());
        if held.len() >= MOST_KEPT {
            held.clear();
        }
        held.insert(uri.to_owned(), (Instant::now(), set.clone()));
        Ok(set)
    }

    /// The claims of an id_token, once its signature, who made it, who it is for, its time and its
    /// nonce are right.
    pub async fn claims(
        &self,
        token: &str,
        jwks: &str,
        client: &str,
        nonce: &str,
        issuer: impl Fn(&str, &Map<String, Value>) -> bool,
    ) -> Asked<Map<String, Value>> {
        let token = SignedToken::read(token).map_err(|_| "its id_token cannot be read")?;
        let keys = self.keys(jwks, token.key()).await?;
        let key = match token.key() {
            Some(kid) => keys.iter().find(|(name, _)| name.as_deref() == Some(kid)),
            None if keys.len() == 1 => keys.first(),
            None => None,
        };
        let (_, key) = key.ok_or("its id_token is signed with a key it does not name")?;
        if !token.by(key) {
            return Err("its id_token is not signed by the key it names".into());
        }
        let claims: Map<String, Value> =
            token.claims().map_err(|_| "its id_token says nothing that can be read")?;
        let number = |name: &str| claims.get(name).and_then(Value::as_f64);
        let now = chrono::Utc::now().timestamp() as f64;
        if number("exp").is_none_or(|ends| ends + APART <= now)
            || number("nbf").is_some_and(|begins| begins - APART > now)
        {
            return Err("its id_token is over, or has not begun".into());
        }
        let ours = match claims.get("aud") {
            Some(Value::String(one)) => one == client,
            Some(Value::Array(all)) => all.iter().any(|one| one == client),
            _ => false,
        };
        if !ours || claims.get("sub").and_then(Value::as_str).is_none() {
            return Err("its id_token is for someone else, or about nobody".into());
        }
        let text = |name: &str| claims.get(name).and_then(Value::as_str);
        if !issuer(text("iss").unwrap_or_default(), &claims) {
            return Err("its id_token was made by someone else".into());
        }
        if text("azp").is_some_and(|party| party != client)
            || text("azp").is_none()
                && claims.get("aud").and_then(Value::as_array).is_some_and(|a| a.len() > 1)
        {
            return Err("its id_token is for someone else".into());
        }
        if !same(text("nonce").unwrap_or_default(), nonce) {
            return Err("its id_token answers another request".into());
        }
        Ok(claims)
    }
}
