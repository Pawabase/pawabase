//! Keys that sign, and keys that check.

use crate::secret::{Secret, decode, encode, sha256};
use ax1s_core::{Error, Result};
use base64::{Engine, engine::general_purpose::STANDARD};
use ring::{
    hmac,
    rand::SystemRandom,
    signature::{
        self, ECDSA_P256_SHA256_FIXED, ECDSA_P256_SHA256_FIXED_SIGNING, EcdsaKeyPair,
        Ed25519KeyPair, KeyPair, RsaKeyPair, RsaPublicKeyComponents,
    },
};
use serde_json::{Value, json};
use std::{fmt, sync::Arc};

/// A key that signs tokens. It knows how it signs, and a token cannot ask for something else.
#[derive(Clone)]
pub struct SigningKey(Arc<Inner>);

struct Inner {
    id: String,
    pair: Pair,
    public: PublicKey,
    /// As it can be read again.
    der: Vec<u8>,
}

enum Pair {
    Shared(hmac::Key),
    Ed25519(Box<Ed25519KeyPair>),
    P256(Box<EcdsaKeyPair>),
    Rsa(Box<RsaKeyPair>),
}

/// A key that only checks: your own, or one that someone else published.
///
/// ```
/// use ax1s_auth::{PublicKey, SignedToken, SigningKey};
/// use serde_json::json;
///
/// let mine = SigningKey::ed25519();
/// let token = mine.token("monday", &json!({ "sub": "42" }))?;
///
/// let token = SignedToken::read(token.show())?;
/// assert_eq!(token.key(), Some("monday"));
/// assert!(token.by(mine.public()));
/// assert_eq!(token.claims::<serde_json::Value>()?["sub"], "42");
/// # ax1s_core::Result::<()>::Ok(())
/// ```
#[derive(Clone)]
pub struct PublicKey(pub(crate) Kind);

#[derive(Clone)]
pub(crate) enum Kind {
    Shared(hmac::Key),
    Ed25519(Vec<u8>),
    /// `4`, then x and y.
    P256(Vec<u8>),
    P384(Vec<u8>),
    Rsa {
        n: Vec<u8>,
        e: Vec<u8>,
        /// The only way it signs, when its owner said so.
        alg: Option<&'static str>,
    },
}

/// The ways to sign with RSA.
const RSA: [(&str, &signature::RsaParameters); 6] = [
    ("RS256", &signature::RSA_PKCS1_2048_8192_SHA256),
    ("RS384", &signature::RSA_PKCS1_2048_8192_SHA384),
    ("RS512", &signature::RSA_PKCS1_2048_8192_SHA512),
    ("PS256", &signature::RSA_PSS_2048_8192_SHA256),
    ("PS384", &signature::RSA_PSS_2048_8192_SHA384),
    ("PS512", &signature::RSA_PSS_2048_8192_SHA512),
];

impl fmt::Debug for PublicKey {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "PublicKey({})", self.algorithm())
    }
}

impl PublicKey {
    /// An Ed25519 key of 32 bytes.
    pub fn from_ed25519(bytes: &[u8]) -> Option<Self> {
        (bytes.len() == 32).then(|| Self(Kind::Ed25519(bytes.into())))
    }

    /// Reads one as others publish it (JWK): Ed25519, P-256, P-384 or RSA. `None` for a key of
    /// another kind, or for something else than signing.
    pub fn from_jwk(jwk: &Value) -> Option<Self> {
        let text = |name: &str| jwk.get(name)?.as_str();
        let bytes = |name: &str| decode(text(name)?);
        if text("use").is_some_and(|what| what != "sig") {
            return None;
        }
        let point = |size: usize| {
            let (x, y) = (bytes("x")?, bytes("y")?);
            (x.len() == size && y.len() == size).then(|| [&[4], &x[..], &y[..]].concat())
        };
        Some(Self(match (text("kty")?, text("crv")) {
            ("OKP", Some("Ed25519")) => return Self::from_ed25519(&bytes("x")?),
            ("EC", Some("P-256")) => Kind::P256(point(32)?),
            ("EC", Some("P-384")) => Kind::P384(point(48)?),
            ("RSA", _) => {
                let alg = match text("alg") {
                    None => None,
                    Some(alg) => Some(RSA.iter().find(|(name, _)| *name == alg)?.0),
                };
                return Some(Self::rsa(bytes("n")?, bytes("e")?, alg));
            }
            _ => return None,
        }))
    }

    /// The way it signs, as tokens name it.
    pub fn algorithm(&self) -> &'static str {
        match &self.0 {
            Kind::Shared(_) => "HS256",
            Kind::Ed25519(_) => "EdDSA",
            Kind::P256(_) => "ES256",
            Kind::P384(_) => "ES384",
            Kind::Rsa { alg, .. } => alg.unwrap_or("RS256"),
        }
    }

    /// Whether it signed this message.
    pub fn check(&self, message: &[u8], signed: &[u8]) -> bool {
        self.check_as(self.algorithm(), message, signed)
    }

    /// The same for a token that names the way it was signed. An RSA key can sign in several
    /// ways, unless its owner said which. All others have one, and no token changes that.
    pub(crate) fn check_as(&self, alg: &str, message: &[u8], signed: &[u8]) -> bool {
        if let Kind::Rsa { n, e, alg: only } = &self.0 {
            let way = RSA.iter().find(|(name, _)| *name == alg);
            return only.is_none_or(|only| only == alg)
                && way.is_some_and(|(_, way)| {
                    RsaPublicKeyComponents { n, e }.verify(way, message, signed).is_ok()
                });
        }
        alg == self.algorithm()
            && match &self.0 {
                Kind::Shared(key) => hmac::verify(key, message, signed).is_ok(),
                Kind::Ed25519(key) => check(&signature::ED25519, key, message, signed),
                Kind::P256(key) => check(&ECDSA_P256_SHA256_FIXED, key, message, signed),
                Kind::P384(key) => check(&signature::ECDSA_P384_SHA384_FIXED, key, message, signed),
                Kind::Rsa { .. } => false,
            }
    }

    /// As others read it (JWK), under this name. `None` for a shared secret.
    pub fn to_jwk(&self, name: &str) -> Option<Value> {
        let mut jwk = jwk(self)?;
        jwk["kid"] = name.into();
        jwk["alg"] = self.algorithm().into();
        jwk["use"] = "sig".into();
        Some(jwk)
    }

    /// Without the zeros that some put in front, which `ring` does not take.
    pub(crate) fn rsa(n: Vec<u8>, e: Vec<u8>, alg: Option<&'static str>) -> Self {
        let trim = |bytes: Vec<u8>| {
            let zeros = bytes.iter().take_while(|byte| **byte == 0).count();
            bytes[zeros..].to_vec()
        };
        Self(Kind::Rsa { n: trim(n), e: trim(e), alg })
    }
}

fn check(
    kind: &'static dyn signature::VerificationAlgorithm,
    key: &[u8],
    message: &[u8],
    signed: &[u8],
) -> bool {
    signature::UnparsedPublicKey::new(kind, key).verify(message, signed).is_ok()
}

fn broken(what: &str) -> Error {
    Error::internal(format!("This is not {what}."))
}

impl SigningKey {
    /// One secret for signing and checking (HS256): for tokens that only you read. It needs at
    /// least 32 letters.
    pub fn shared(secret: &str) -> Result<Self> {
        if secret.len() < 32 {
            return Err(Error::internal("A shared secret needs at least 32 letters."));
        }
        let key = || hmac::Key::new(hmac::HMAC_SHA256, secret.as_bytes());
        Ok(Self::new(Pair::Shared(key()), PublicKey(Kind::Shared(key())), Vec::new()))
    }

    /// A new Ed25519 key: small and fast. Keep it with [`SigningKey::to_pem`].
    ///
    /// # Panics
    /// When the system has no random bytes.
    pub fn ed25519() -> Self {
        let der = Ed25519KeyPair::generate_pkcs8(&SystemRandom::new());
        Self::from_der(der.expect("the system gives random bytes").as_ref()).expect("just made")
    }

    /// The Ed25519 key that comes from these 32 random bytes. They are the secret.
    pub fn from_ed25519(secret: &[u8; 32]) -> Self {
        let pair = Ed25519KeyPair::from_seed_unchecked(secret).expect("any 32 bytes are a key");
        let public = PublicKey(Kind::Ed25519(pair.public_key().as_ref().into()));
        Self::new(Pair::Ed25519(Box::new(pair)), public, Vec::new())
    }

    /// A new P-256 key (ES256), which everyone can check.
    ///
    /// # Panics
    /// When the system has no random bytes.
    pub fn p256() -> Self {
        let kind = &ECDSA_P256_SHA256_FIXED_SIGNING;
        let der = EcdsaKeyPair::generate_pkcs8(kind, &SystemRandom::new());
        Self::from_der(der.expect("the system gives random bytes").as_ref()).expect("just made")
    }

    /// Reads a key: Ed25519, P-256 or RSA, in PKCS#8, which begins with
    /// `-----BEGIN PRIVATE KEY-----`.
    pub fn from_pem(text: &str) -> Result<Self> {
        let what = "a key that begins with `-----BEGIN PRIVATE KEY-----`";
        // In a variable of the environment, lines often end with `\n` in two letters.
        let text = text.replace("\\n", "\n");
        let body = text
            .split_once("-----BEGIN PRIVATE KEY-----")
            .and_then(|(_, rest)| rest.split_once("-----END PRIVATE KEY-----"))
            .ok_or_else(|| broken(what))?;
        let body: String = body.0.split_whitespace().collect();
        Self::from_der(&STANDARD.decode(body).map_err(|_| broken(what))?)
    }

    fn from_der(der: &[u8]) -> Result<Self> {
        let random = SystemRandom::new();
        let (pair, public) = if let Ok(pair) = Ed25519KeyPair::from_pkcs8_maybe_unchecked(der) {
            let public = PublicKey(Kind::Ed25519(pair.public_key().as_ref().into()));
            (Pair::Ed25519(Box::new(pair)), public)
        } else if let Ok(pair) =
            EcdsaKeyPair::from_pkcs8(&ECDSA_P256_SHA256_FIXED_SIGNING, der, &random)
        {
            let public = PublicKey(Kind::P256(pair.public_key().as_ref().into()));
            (Pair::P256(Box::new(pair)), public)
        } else if let Ok(pair) = RsaKeyPair::from_pkcs8(der) {
            let parts = RsaPublicKeyComponents::<Vec<u8>>::from(pair.public_key());
            (Pair::Rsa(Box::new(pair)), PublicKey::rsa(parts.n, parts.e, Some("RS256")))
        } else {
            return Err(broken("an Ed25519, P-256 or RSA key of at least 2048 bits, in PKCS#8"));
        };
        Ok(Self::new(pair, public, der.into()))
    }

    fn new(pair: Pair, public: PublicKey, der: Vec<u8>) -> Self {
        let mut key = Inner { id: String::new(), pair, public, der };
        key.id = match &key.public {
            // A hash of a weak secret would help to guess it.
            PublicKey(Kind::Shared(_)) => "shared".into(),
            public => encode(&sha256(jwk(public).unwrap_or_default().to_string()))[..16].into(),
        };
        Self(Arc::new(key))
    }

    /// The key as a text that [`SigningKey::from_pem`] reads. `None` for a shared secret, and for
    /// a key that was made of bytes.
    pub fn to_pem(&self) -> Option<Secret> {
        if self.0.der.is_empty() {
            return None;
        }
        let body = STANDARD.encode(&self.0.der);
        let mut text = String::from("-----BEGIN PRIVATE KEY-----\n");
        for (i, letter) in body.chars().enumerate() {
            if i > 0 && i % 64 == 0 {
                text.push('\n');
            }
            text.push(letter);
        }
        text.push_str("\n-----END PRIVATE KEY-----\n");
        Some(Secret::new(text))
    }

    /// Its name, which stands in every token. It is made from the public key.
    pub fn id(&self) -> &str {
        &self.0.id
    }

    /// The half that checks.
    pub fn public(&self) -> &PublicKey {
        &self.0.public
    }

    pub(crate) fn jwk(&self) -> Option<Value> {
        self.0.public.to_jwk(self.id())
    }

    /// Signs these bytes.
    pub fn sign(&self, message: &[u8]) -> Result<Vec<u8>> {
        let random = SystemRandom::new();
        let failed = |_| Error::internal("Signing did not work.");
        Ok(match &self.0.pair {
            Pair::Shared(key) => hmac::sign(key, message).as_ref().into(),
            Pair::Ed25519(pair) => pair.sign(message).as_ref().into(),
            Pair::P256(pair) => pair.sign(&random, message).map_err(failed)?.as_ref().into(),
            Pair::Rsa(pair) => {
                let mut out = vec![0; pair.public().modulus_len()];
                pair.sign(&signature::RSA_PKCS1_SHA256, &random, message, &mut out)
                    .map_err(failed)?;
                out
            }
        })
    }

    /// Signs a token with these claims, as they are. `name` is what others know the key by:
    /// [`SigningKey::id`], or one of your own. See [`Tokens`](crate::Tokens) for tokens with a
    /// time and an issuer.
    pub fn token(&self, name: &str, claims: &Value) -> Result<Secret> {
        let head = json!({ "alg": self.0.public.algorithm(), "typ": "JWT", "kid": name });
        let part = |value: &Value| encode(value.to_string().as_bytes());
        let signed = format!("{}.{}", part(&head), part(claims));
        let signature = encode(&self.sign(signed.as_bytes())?);
        Ok(Secret::new(format!("{signed}.{signature}")))
    }
}

/// With its members in the order of the alphabet, as RFC 7638 wants them for the name.
fn jwk(key: &PublicKey) -> Option<Value> {
    let point = |name: &str, point: &[u8]| {
        let (x, y) = point[1..].split_at(point.len() / 2);
        json!({ "crv": name, "kty": "EC", "x": encode(x), "y": encode(y) })
    };
    Some(match &key.0 {
        Kind::Shared(_) => return None,
        Kind::Ed25519(x) => json!({ "crv": "Ed25519", "kty": "OKP", "x": encode(x) }),
        Kind::P256(both) => point("P-256", both),
        Kind::P384(both) => point("P-384", both),
        Kind::Rsa { n, e, .. } => json!({ "e": encode(e), "kty": "RSA", "n": encode(n) }),
    })
}

impl fmt::Debug for SigningKey {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "SigningKey({}, {})", self.0.public.algorithm(), self.id())
    }
}
