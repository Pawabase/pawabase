//! Signing in with other services (OAuth 2 and OpenID Connect).

mod breaches;
mod profile;
mod provider;
mod types;
pub(crate) mod web;

pub use breaches::Breaches;
pub use profile::Profile;
pub use provider::Provider;
pub use types::{Away, Back, Came, ProviderTokens};

use crate::{
    Claims, RemoteKeys, Secret, Store,
    secret::{encode, same, sha256},
    store::{after, now},
};
use ax1s_core::{Error, OrError, Result};
use hashbrown::HashMap;
use provider::{ClientSecret, Kind};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{sync::Arc, time::Duration};
use tokio::sync::OnceCell;
use web::{Web, safe};

/// Lets people sign in with Google, GitHub and others.
///
/// ```no_run
/// # async fn run(coming_back: ax1s_auth::Back, cookie: &str) -> ax1s_core::Result {
/// use ax1s_auth::{OAuth, Provider, Store};
///
/// let oauth = OAuth::new(&Store::memory(), "https://example.com/sign-in/callback", [
///     Provider::google("id", "secret"),
///     Provider::github("id", "secret"),
/// ])?;
///
/// // Send them there, and keep `away.state` in a cookie:
/// let away = oauth.begin("google", "/dashboard").await?;
///
/// // They come back with `?code=…&state=…`:
/// let came = oauth.finish(coming_back, cookie).await?;
/// println!("{:?} goes on to {}", came.profile.email, came.next);
/// # Ok(()) }
/// ```
///
/// With `ax1s-http`, `away` is an answer that does both, and `came` is an argument: see the
/// README. Every way back works once, in the browser that left (`state`), for the code that it
/// was made for (PKCE), and with a signed answer for this very question (`nonce`).
#[derive(Clone)]
pub struct OAuth(Arc<Inner>);

struct Inner {
    store: Store,
    web: Web,
    back: String,
    providers: HashMap<String, One>,
}

struct One {
    provider: Provider,
    /// What it says about itself, once it was asked.
    known: OnceCell<Known>,
}

/// Where everything is.
#[derive(Clone)]
struct Known {
    authorize: String,
    token: String,
    /// Who signs, and with what.
    signer: Option<(String, RemoteKeys)>,
}

/// What is remembered while someone is away.
#[derive(Serialize, Deserialize)]
struct Gone {
    provider: String,
    verifier: String,
    nonce: String,
    next: String,
    link: Option<String>,
}

#[derive(Deserialize)]
struct Discovery {
    issuer: String,
    authorization_endpoint: String,
    token_endpoint: String,
    jwks_uri: String,
}

impl OAuth {
    /// `back` is where people come back to. It has to be known to each service.
    pub fn new(
        store: &Store,
        back: &str,
        providers: impl IntoIterator<Item = Provider>,
    ) -> Result<Self> {
        let one =
            |provider: Provider| (provider.name.clone(), One { provider, known: OnceCell::new() });
        Ok(Self(Arc::new(Inner {
            store: store.clone(),
            web: Web::new()?,
            back: back.into(),
            providers: providers.into_iter().map(one).collect(),
        })))
    }

    /// The names of the services, for the buttons on your page.
    pub fn names(&self) -> Vec<&str> {
        let mut names: Vec<&str> = self.0.providers.keys().map(String::as_str).collect();
        names.sort_unstable();
        names
    }

    fn one(&self, name: &str) -> Result<&One> {
        self.0.providers.get(name).or_not_found("You cannot sign in with this service.")
    }

    async fn known<'a>(&self, one: &'a One) -> Result<&'a Known> {
        let ask = || async {
            match &one.provider.kind {
                Kind::Asked { authorize, token, .. } => {
                    safe(token)?;
                    Ok(Known { authorize: authorize.clone(), token: token.clone(), signer: None })
                }
                Kind::Open { issuer } => {
                    let issuer = issuer.trim_end_matches('/');
                    let url = format!("{issuer}/.well-known/openid-configuration");
                    let found: Discovery = self.0.web.get(&url).await?;
                    // Microsoft writes `{tenantid}` there, or the id for a name.
                    let same = found.issuer.trim_end_matches('/') == issuer
                        || (issuer.starts_with("https://login.microsoftonline.com/")
                            && found.issuer.starts_with("https://login.microsoftonline.com/"));
                    if !same {
                        return Err(Error::internal(format!(
                            "{issuer} says that it is {}. Use that one.",
                            found.issuer
                        )));
                    }
                    safe(&found.token_endpoint)?;
                    let keys = RemoteKeys::with(&found.jwks_uri, self.0.web.clone())?;
                    Ok(Known {
                        authorize: found.authorization_endpoint,
                        token: found.token_endpoint,
                        signer: Some((found.issuer, keys)),
                    })
                }
            }
        };
        one.known.get_or_try_init(ask).await
    }

    /// Sends someone away to sign in. `next` is where they go after it, on your site: an address
    /// that leads elsewhere becomes `/`.
    pub async fn begin(&self, provider: &str, next: &str) -> Result<Away> {
        self.leave(provider, next, None).await
    }

    /// Sends someone away who is signed in, to add this service to their account.
    pub async fn link(&self, provider: &str, next: &str, user: impl ToString) -> Result<Away> {
        self.leave(provider, next, Some(user.to_string())).await
    }

    async fn leave(&self, name: &str, next: &str, link: Option<String>) -> Result<Away> {
        let one = self.one(name)?;
        let (provider, known) = (&one.provider, self.known(one).await?);
        let (state, verifier, nonce) = (Secret::random(), Secret::random(), Secret::random());
        let challenge = encode(&sha256(verifier.show()));
        let scope = provider.scopes.join(" ");
        let mut asked = vec![
            ("response_type", "code"),
            ("client_id", &provider.id),
            ("redirect_uri", &self.0.back),
            ("scope", &scope),
            ("state", state.show()),
            ("code_challenge", &challenge),
            ("code_challenge_method", "S256"),
        ];
        if known.signer.is_some() {
            asked.push(("nonce", nonce.show()));
        }
        asked.extend(provider.more.iter().map(|(name, value)| (&**name, &**value)));
        let query = form_urlencoded::Serializer::new(String::new()).extend_pairs(asked).finish();
        let join = if known.authorize.contains('?') { '&' } else { '?' };
        let url = format!("{}{join}{query}", known.authorize);

        let gone = Gone {
            provider: name.into(),
            verifier: verifier.into_string(),
            nonce: nonce.into_string(),
            next: here(next).into(),
            link,
        };
        let ends = after(Duration::from_secs(900));
        self.0.store.put(&away(state.show()), "", ends, &gone).await?;
        Ok(Away { url, state, form: provider.form })
    }

    /// Who came back. `cookie` is the `state` that their browser kept.
    pub async fn finish(&self, back: Back, cookie: &str) -> Result<Came> {
        let lost = || {
            Error::unauthorized("Signing in took too long, or began in another browser. Try again.")
                .code("lost_state")
        };
        let state = back.state.as_deref().unwrap_or_default();
        // Someone could send another person their own way back, and so sign them in as themselves.
        if state.is_empty() || !same(state, cookie) {
            return Err(lost());
        }
        let gone: Gone = self.0.store.take(&away(state)).await?.ok_or_else(lost)?;
        if let Some(error) = back.error {
            tracing::info!(provider = gone.provider, error, "someone did not sign in");
            return Err(Error::unauthorized("You did not finish signing in.").code("not_finished"));
        }
        let code = back.code.ok_or_else(lost)?;
        let one = self.one(&gone.provider)?;
        let known = self.known(one).await?;
        if let (Some(said), Some((issuer, _))) = (&back.iss, &known.signer)
            && !issuer.contains("{tenantid}")
            && said != issuer
        {
            return Err(lost());
        }
        let form = [
            ("grant_type", "authorization_code"),
            ("code", &code),
            ("redirect_uri", &self.0.back),
            ("code_verifier", &gone.verifier),
        ];
        let tokens = self.exchange(one, known, &form).await?;
        let mut profile = self.profile(one, known, &tokens, &gone.nonce).await?;
        profile.provider.clone_from(&gone.provider);
        if profile.name.is_none() {
            profile.name = back.user.as_deref().and_then(apple_name);
        }
        Ok(Came { profile, tokens, next: gone.next, link: gone.link })
    }

    async fn profile(
        &self,
        one: &One,
        known: &Known,
        tokens: &ProviderTokens,
        nonce: &str,
    ) -> Result<Profile> {
        if let Kind::Asked { about, read, .. } = &one.provider.kind {
            return Profile::ask(&self.0.web, about, &tokens.access_token, *read).await;
        }
        let refused = || {
            Error::unauthorized("The other service did not say who came.").code("provider_refused")
        };
        let token = tokens.id_token.as_deref().ok_or_else(refused)?;
        let (issuer, keys) = known.signer.as_ref().ok_or_else(refused)?;
        let ours = |claims: &Claims| {
            let tenant = claims.get::<String>("tid").unwrap_or_default();
            claims.iss == issuer.replace("{tenantid}", &tenant)
        };
        let id = &one.provider.id;
        let claims = keys.check_if(token, ours, id).await?;
        // With more than one audience, it says who asked.
        let asked = claims.get::<String>("azp").is_none_or(|asked| asked == *id);
        let answers = claims.get::<String>("nonce").is_some_and(|said| same(said, nonce));
        if !asked || !answers {
            return Err(refused());
        }
        Profile::open(&claims)
    }

    async fn exchange(
        &self,
        one: &One,
        known: &Known,
        form: &[(&str, &str)],
    ) -> Result<ProviderTokens> {
        let provider = &one.provider;
        let secret = match &provider.secret {
            ClientSecret::None => None,
            ClientSecret::Text(text) => Some(text.clone()),
            ClientSecret::Apple { team, key_id, key } => {
                let now = now() / 1000;
                let claims = json!({ "iss": team, "iat": now, "exp": now + 300,
                    "aud": "https://appleid.apple.com", "sub": provider.id });
                Some(key.token_as(key_id, &claims)?.into_string())
            }
        };
        let mut form = form.to_vec();
        let mut request = self.0.web.0.post(&known.token);
        match &secret {
            Some(secret) if provider.basic => {
                request = request.basic_auth(&provider.id, Some(secret));
            }
            _ => {
                form.push(("client_id", &provider.id));
                form.extend(secret.as_deref().map(|secret| ("client_secret", secret)));
            }
        }
        let answer: Value = Web::json(request.form(&form)).await?;
        // GitHub says 200 also when it refuses.
        if let Some(error) = answer.get("error") {
            tracing::warn!(provider = provider.name, %error, "another service refused");
            return Err(Error::unauthorized("The other service refused. Try again.")
                .code("provider_refused"));
        }
        serde_json::from_value(answer).or_unavailable("The other service gave no token.")
    }

    /// Another token to ask with, when the first is over.
    pub async fn renew(&self, provider: &str, refresh_token: &str) -> Result<ProviderTokens> {
        let one = self.one(provider)?;
        let form = [("grant_type", "refresh_token"), ("refresh_token", refresh_token)];
        let mut tokens = self.exchange(one, self.known(one).await?, &form).await?;
        // Many keep the old one.
        tokens.refresh_token.get_or_insert_with(|| refresh_token.into());
        Ok(tokens)
    }

    /// A token for your program itself, with no user (client credentials).
    pub async fn myself(&self, provider: &str) -> Result<ProviderTokens> {
        let one = self.one(provider)?;
        let scope = one.provider.scopes.join(" ");
        let form = [("grant_type", "client_credentials"), ("scope", &*scope)];
        self.exchange(one, self.known(one).await?, &form).await
    }
}

fn away(state: &str) -> String {
    format!("away:{}", encode(&sha256(state)))
}

/// A path on this site, or `/`. Browsers read `//other.com` and `/\other.com` as another site.
pub(crate) fn here(next: &str) -> &str {
    let bytes = next.as_bytes();
    let fine = bytes.first() == Some(&b'/')
        && !matches!(bytes.get(1), Some(b'/' | b'\\'))
        && !next.contains(|c: char| c.is_control() || c == '\\');
    if fine { next } else { "/" }
}

/// `{"name":{"firstName":"Ada","lastName":"Lovelace"}}`. It is not signed: good for a greeting.
fn apple_name(user: &str) -> Option<String> {
    let user: Value = serde_json::from_str(user).ok()?;
    let part = |path: &str| user.pointer(path).and_then(Value::as_str);
    let parts = [part("/name/firstName"), part("/name/lastName")];
    let name = parts.into_iter().flatten().collect::<Vec<_>>().join(" ");
    (!name.trim().is_empty()).then_some(name)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nobody_is_sent_elsewhere() {
        assert_eq!(here("/a?b=/c"), "/a?b=/c");
        for bad in ["", "a", "//evil.com", "/\\evil.com", "https://evil.com", "/\t/evil.com"] {
            assert_eq!(here(bad), "/", "{bad:?}");
        }
    }
}
