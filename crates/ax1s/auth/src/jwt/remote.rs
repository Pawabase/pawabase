//! Tokens that someone else signs.

use super::{Claims, PublicKey, SignedToken, wrong};
use crate::oauth::web::{Web, safe};
use ax1s_core::{OrError, Result};
use serde_json::Value;
use std::{
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::sync::Mutex;

/// The public keys of a service that signs tokens, fetched when needed: for tokens of Auth0,
/// Keycloak, Clerk, Cognito, Firebase and others.
///
/// ```no_run
/// # async fn run(token: &str) -> ax1s_core::Result {
/// use ax1s_auth::RemoteKeys;
///
/// let keys = RemoteKeys::new("https://example.com/.well-known/jwks.json")?;
/// let claims = keys.check(token, "https://example.com", "my-api").await?;
/// # Ok(()) }
/// ```
#[derive(Clone)]
pub struct RemoteKeys(Arc<Inner>);

struct Inner {
    url: String,
    web: Web,
    kept: Mutex<Option<(Instant, Arc<Keys>)>>,
}

/// How long the keys are kept.
const KEYS_LAST: Duration = Duration::from_secs(3600);

type Keys = Vec<(Option<String>, PublicKey)>;

impl RemoteKeys {
    /// The address of the keys (JWKS).
    pub fn new(url: &str) -> Result<Self> {
        Self::with(url, Web::new()?)
    }

    pub(crate) fn with(url: &str, web: Web) -> Result<Self> {
        safe(url)?;
        Ok(Self(Arc::new(Inner { url: url.into(), web, kept: Mutex::new(None) })))
    }

    /// The keys, asked for once an hour, or sooner when there is a token with a new one. But not
    /// more than every ten seconds: anyone can send a token with a made-up key.
    async fn keys(&self, new: bool) -> Result<Arc<Keys>> {
        let mut kept = self.0.kept.lock().await;
        let age = if new { Duration::from_secs(10) } else { KEYS_LAST };
        if let Some((when, keys)) = &*kept
            && when.elapsed() < age
        {
            return Ok(keys.clone());
        }
        let answer: Value = match self.0.web.get(&self.0.url).await {
            Ok(answer) => answer,
            // The old ones are better than none, and are not asked for again right away.
            Err(error) => match &mut *kept {
                Some((when, keys)) => {
                    tracing::warn!("the keys at {} cannot be read: {error:?}", self.0.url);
                    let soon = KEYS_LAST - Duration::from_secs(60);
                    *when = Instant::now().checked_sub(soon).unwrap_or_else(Instant::now);
                    return Ok(keys.clone());
                }
                None => return Err(error),
            },
        };
        let list = answer.get("keys").and_then(Value::as_array);
        let list = list.or_unavailable("The service that signs tokens gave no keys.")?;
        let read = |jwk: &Value| {
            let id = jwk.get("kid").and_then(Value::as_str).map(str::to_owned);
            Some((id, PublicKey::from_jwk(jwk)?))
        };
        let keys = Arc::new(list.iter().filter_map(read).collect::<Vec<_>>());
        *kept = Some((Instant::now(), keys.clone()));
        Ok(keys)
    }

    /// What a token says, when this issuer signed it for this audience and it is not over.
    pub async fn check(&self, token: &str, issuer: &str, audience: &str) -> Result<Claims> {
        self.check_if(token, |claims| claims.iss == issuer, audience).await
    }

    pub(crate) async fn check_if(
        &self,
        token: &str,
        issuer: impl Fn(&Claims) -> bool,
        audience: &str,
    ) -> Result<Claims> {
        let token = SignedToken::read(token)?;
        for new in [false, true] {
            let keys = self.keys(new).await?;
            let named = |id: &Option<String>| match (id, &token.head.kid) {
                (Some(id), Some(wanted)) => id == wanted,
                _ => true,
            };
            let mut known = keys.iter().filter(|(id, _)| named(id)).peekable();
            if known.peek().is_some() {
                return match known.any(|(_, key)| token.by(key)) {
                    true => token.good_claims(issuer, Some(audience)),
                    false => Err(wrong()),
                };
            }
        }
        Err(wrong())
    }
}
