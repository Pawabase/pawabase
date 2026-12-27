//! Tokens that say themselves who someone is, signed (JWT).

mod keys;
mod refresh;
#[cfg(feature = "oauth")]
mod remote;

pub(crate) use keys::Kind;
pub use keys::{PublicKey, SigningKey};
pub use refresh::{Pair, Refresh};
#[cfg(feature = "oauth")]
pub use remote::RemoteKeys;

use crate::{
    secret::{decode, encode, random},
    store::now,
};
use ax1s_core::{Error, IntoDuration, OrError, Result};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Map, Value, json};
use std::{fmt, sync::Arc};

/// Makes and checks signed tokens, without asking a store.
///
/// ```
/// use ax1s_auth::{Claims, SigningKey, Tokens};
///
/// let tokens = Tokens::new("https://api.example.com", SigningKey::ed25519());
/// let token = tokens.make(Claims::of(42).grants(["posts:read"]), "10m")?;
///
/// let claims = tokens.check(token.show())?;
/// assert_eq!(claims.sub, "42");
/// # ax1s_core::Result::<()>::Ok(())
/// ```
///
/// Nobody can take such a token back, so let it last minutes, and use [`Refresh`] for the days.
/// Other services check it with your public keys: serve [`Tokens::public`] under
/// `/.well-known/jwks.json`.
#[derive(Clone)]
pub struct Tokens(Arc<Inner>);

struct Inner {
    issuer: String,
    audience: Option<String>,
    /// The first signs. All of them check.
    keys: Vec<SigningKey>,
}

/// What a token says.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct Claims {
    /// Who it is about.
    #[serde(default)]
    pub sub: String,
    /// Who made it.
    #[serde(default)]
    pub iss: String,
    /// Who it is for.
    #[serde(default, skip_serializing_if = "Value::is_null")]
    pub aud: Value,
    /// When it is over, in seconds since 1970.
    #[serde(default)]
    pub exp: f64,
    /// When it was made.
    #[serde(default)]
    pub iat: f64,
    /// Its own name.
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub jti: String,
    /// What its owner may do, with spaces in between.
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub scope: String,
    /// Everything else.
    #[serde(flatten)]
    pub more: Map<String, Value>,
}

impl Claims {
    /// About this user.
    pub fn of(user: impl ToString) -> Self {
        Self { sub: user.to_string(), ..Self::default() }
    }

    /// Says what they may do.
    pub fn grants(mut self, may: impl Into<crate::Grants>) -> Self {
        self.scope = may.into().iter().collect::<Vec<_>>().join(" ");
        self
    }

    /// Says something else.
    pub fn with(mut self, name: &str, value: impl Into<Value>) -> Self {
        self.more.insert(name.into(), value.into());
        self
    }

    /// Reads something else that it says.
    pub fn get<T: DeserializeOwned>(&self, name: &str) -> Option<T> {
        serde_json::from_value(self.more.get(name)?.clone()).ok()
    }

    /// Whether it is for this one.
    pub(crate) fn is_for(&self, audience: &str) -> bool {
        match &self.aud {
            Value::String(one) => one == audience,
            Value::Array(all) => all.iter().any(|one| one == audience),
            _ => false,
        }
    }
}

#[derive(Deserialize)]
pub(crate) struct Head {
    pub alg: String,
    #[serde(default)]
    pub kid: Option<String>,
    #[serde(default)]
    crit: Option<Value>,
}

/// A signed token taken apart, with nothing checked yet: for tokens that [`Tokens`] and
/// `RemoteKeys` do not fit. Ask [`SignedToken::by`] before you believe a word of it, and look at
/// its time and whom it is for yourself.
pub struct SignedToken<'a> {
    pub(crate) head: Head,
    signed: &'a str,
    body: &'a str,
    signature: Vec<u8>,
}

/// How far clocks may be apart, in seconds.
const APART: f64 = 60.0;

fn wrong() -> Error {
    Error::unauthorized("This token is wrong, or over.").code("wrong_token")
}

impl fmt::Debug for SignedToken<'_> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "SignedToken({}, {:?})", self.head.alg, self.head.kid)
    }
}

impl<'a> SignedToken<'a> {
    /// Takes it apart. A token has at most 16 KB.
    pub fn read(token: &'a str) -> Result<Self> {
        if token.len() > 16 * 1024 {
            return Err(wrong());
        }
        let read = || {
            let (signed, signature) = token.rsplit_once('.')?;
            let (head, body) = signed.split_once('.')?;
            let head: Head = serde_json::from_slice(&decode(head)?).ok()?;
            // Something we have to understand, and do not.
            if head.crit.is_some() || body.contains('.') {
                return None;
            }
            Some(Self { head, signed, body, signature: decode(signature)? })
        };
        read().ok_or_else(wrong)
    }

    /// Whether this key signed it. The key says how, and not the token.
    pub fn by(&self, key: &PublicKey) -> bool {
        key.check_as(&self.head.alg, self.signed.as_bytes(), &self.signature)
    }

    /// The name of the key it says it was signed with.
    pub fn key(&self) -> Option<&str> {
        self.head.kid.as_deref()
    }

    /// What it says, with nothing of it checked. Only for one whose signature is right.
    pub fn claims<T: DeserializeOwned>(&self) -> Result<T> {
        let read = |bytes: Vec<u8>| serde_json::from_slice(&bytes).ok();
        decode(self.body).and_then(read).ok_or_else(wrong)
    }

    /// What it says. Only for one whose signature is right.
    pub(crate) fn good_claims(
        &self,
        issuer: impl Fn(&Claims) -> bool,
        audience: Option<&str>,
    ) -> Result<Claims> {
        let bytes = decode(self.body).ok_or_else(wrong)?;
        let claims: Claims = serde_json::from_slice(&bytes)
            .or_unauthorized("This token is wrong, or over.")
            .map_err(|error| error.code("wrong_token"))?;
        let now = now() as f64 / 1000.0;
        let begins = claims.more.get("nbf").and_then(Value::as_f64).unwrap_or(0.0);
        if claims.exp + APART <= now {
            return Err(Error::unauthorized("This token is over.").code("old_token"));
        }
        let ours = issuer(&claims) && audience.is_none_or(|audience| claims.is_for(audience));
        if !ours || begins - APART > now {
            return Err(wrong());
        }
        Ok(claims)
    }
}

impl Tokens {
    /// Signs with this key, in the name of this issuer: the address of your service.
    pub fn new(issuer: &str, key: SigningKey) -> Self {
        Self(Arc::new(Inner { issuer: issuer.into(), audience: None, keys: vec![key] }))
    }

    fn edit(mut self, change: impl FnOnce(&mut Inner)) -> Self {
        let inner = Arc::get_mut(&mut self.0);
        change(inner.expect("Tokens are set up before they are shared"));
        self
    }

    /// Who the tokens are for. Those for someone else are refused.
    pub fn audience(self, audience: &str) -> Self {
        self.edit(|inner| inner.audience = Some(audience.into()))
    }

    /// Also takes what this older key signed. Keep it for as long as its tokens last.
    pub fn older(self, key: SigningKey) -> Self {
        self.edit(|inner| inner.keys.push(key))
    }

    /// Signs a token that lasts this long.
    pub fn make(&self, mut claims: Claims, time: impl IntoDuration) -> Result<crate::Secret> {
        let key = &self.0.keys[0];
        let now = now() / 1000;
        claims.iss.clone_from(&self.0.issuer);
        if let (Value::Null, Some(audience)) = (&claims.aud, &self.0.audience) {
            claims.aud = audience.as_str().into();
        }
        claims.iat = now as f64;
        claims.exp = (now + i64::try_from(time.into_duration().as_secs())?) as f64;
        if claims.jti.is_empty() {
            claims.jti = encode(&random::<12>());
        }
        key.token(key.id(), &serde_json::to_value(claims)?)
    }

    /// What a token says, when one of our keys signed it and it is not over.
    pub fn check(&self, token: &str) -> Result<Claims> {
        let token = SignedToken::read(token)?;
        let fits = |key: &&SigningKey| {
            token.head.kid.as_deref().is_none_or(|id| id == key.id()) && token.by(key.public())
        };
        self.0.keys.iter().find(fits).ok_or_else(wrong)?;
        token.good_claims(|claims| claims.iss == self.0.issuer, self.0.audience.as_deref())
    }

    /// The public keys, as others read them (JWKS). Secret keys that are shared are not in it.
    pub fn public(&self) -> Value {
        json!({ "keys": self.0.keys.iter().filter_map(SigningKey::jwk).collect::<Vec<_>>() })
    }
}
