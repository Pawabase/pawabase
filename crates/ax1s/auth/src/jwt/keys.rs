//! Keys that sign, and keys that check.

#[cfg(feature = "oauth")]
use crate::secret::decode;
use crate::secret::{Secret, encode, sha256};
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

/// A key that only checks.
#[derive(Clone)]
pub(crate) enum PublicKey {
    Shared(hmac::Key),
    Ed25519(Vec<u8>),
    /// `4`, then x and y.
    P256(Vec<u8>),
    Rsa {
        n: Vec<u8>,
        e: Vec<u8>,
    },
}

impl PublicKey {
    /// Its name in a token.
    pub fn algorithm(&self) -> &'static str {
        match self {
            Self::Shared(_) => "HS256",
            Self::Ed25519(_) => "EdDSA",
            Self::P256(_) => "ES256",
            Self::Rsa { .. } => "RS256",
        }
    }

    pub fn check(&self, message: &[u8], signed: &[u8]) -> bool {
        match self {
            Self::Shared(key) => hmac::verify(key, message, signed).is_ok(),
            Self::Ed25519(key) => check(&signature::ED25519, key, message, signed),
            Self::P256(key) => check(&ECDSA_P256_SHA256_FIXED, key, message, signed),
            Self::Rsa { n, e } => {
                let kind = &signature::RSA_PKCS1_2048_8192_SHA256;
                RsaPublicKeyComponents { n, e }.verify(kind, message, signed).is_ok()
            }
        }
    }

    /// Reads one as others publish it.
    #[cfg(feature = "oauth")]
    pub fn from_jwk(jwk: &Value) -> Option<Self> {
        let text = |name: &str| jwk.get(name)?.as_str();
        let bytes = |name: &str| decode(text(name)?);
        if text("use").is_some_and(|what| what != "sig") {
            return None;
        }
        match (text("kty")?, text("crv")) {
            ("OKP", Some("Ed25519")) => Some(Self::Ed25519(bytes("x")?)),
            ("EC", Some("P-256")) => Self::p256(&bytes("x")?, &bytes("y")?),
            // Other ways to sign with RSA are not taken for this one.
            ("RSA", _) if text("alg").is_none_or(|alg| alg == "RS256") => {
                Some(Self::rsa(bytes("n")?, bytes("e")?))
            }
            _ => None,
        }
    }

    pub fn p256(x: &[u8], y: &[u8]) -> Option<Self> {
        (x.len() == 32 && y.len() == 32).then(|| Self::P256([&[4], x, y].concat()))
    }

    /// Without the zeros that some put in front, which `ring` does not take.
    pub fn rsa(n: Vec<u8>, e: Vec<u8>) -> Self {
        let trim = |bytes: Vec<u8>| {
            let zeros = bytes.iter().take_while(|byte| **byte == 0).count();
            bytes[zeros..].to_vec()
        };
        Self::Rsa { n: trim(n), e: trim(e) }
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
        Ok(Self::new(Pair::Shared(key()), PublicKey::Shared(key()), Vec::new()))
    }

    /// A new Ed25519 key: small and fast. Keep it with [`SigningKey::to_pem`].
    ///
    /// # Panics
    /// When the system has no random bytes.
    pub fn ed25519() -> Self {
        let der = Ed25519KeyPair::generate_pkcs8(&SystemRandom::new());
        Self::from_der(der.expect("the system gives random bytes").as_ref()).expect("just made")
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
            let public = PublicKey::Ed25519(pair.public_key().as_ref().into());
            (Pair::Ed25519(Box::new(pair)), public)
        } else if let Ok(pair) =
            EcdsaKeyPair::from_pkcs8(&ECDSA_P256_SHA256_FIXED_SIGNING, der, &random)
        {
            let public = PublicKey::P256(pair.public_key().as_ref().into());
            (Pair::P256(Box::new(pair)), public)
        } else if let Ok(pair) = RsaKeyPair::from_pkcs8(der) {
            let parts = RsaPublicKeyComponents::<Vec<u8>>::from(pair.public_key());
            (Pair::Rsa(Box::new(pair)), PublicKey::rsa(parts.n, parts.e))
        } else {
            return Err(broken("an Ed25519, P-256 or RSA key of at least 2048 bits, in PKCS#8"));
        };
        Ok(Self::new(pair, public, der.into()))
    }

    fn new(pair: Pair, public: PublicKey, der: Vec<u8>) -> Self {
        let mut key = Inner { id: String::new(), pair, public, der };
        key.id = match &key.public {
            // A hash of a weak secret would help to guess it.
            PublicKey::Shared(_) => "shared".into(),
            public => encode(&sha256(jwk(public).unwrap_or_default().to_string()))[..16].into(),
        };
        Self(Arc::new(key))
    }

    /// The key as a text that [`SigningKey::from_pem`] reads. `None` for a shared secret.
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

    pub(crate) fn public(&self) -> &PublicKey {
        &self.0.public
    }

    pub(crate) fn jwk(&self) -> Option<Value> {
        let mut jwk = jwk(&self.0.public)?;
        jwk["kid"] = self.id().into();
        jwk["alg"] = self.0.public.algorithm().into();
        jwk["use"] = "sig".into();
        Some(jwk)
    }

    fn sign(&self, message: &[u8]) -> Result<Vec<u8>> {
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

    /// Signs any claims, as they are.
    pub(crate) fn token(&self, claims: &Value) -> Result<Secret> {
        self.token_as(self.id(), claims)
    }

    /// The same, for those who gave the key a name of their own.
    pub(crate) fn token_as(&self, id: &str, claims: &Value) -> Result<Secret> {
        let head = json!({ "alg": self.0.public.algorithm(), "typ": "JWT", "kid": id });
        let part = |value: &Value| encode(value.to_string().as_bytes());
        let signed = format!("{}.{}", part(&head), part(claims));
        let signature = encode(&self.sign(signed.as_bytes())?);
        Ok(Secret::new(format!("{signed}.{signature}")))
    }
}

/// With its members in the order of the alphabet, as RFC 7638 wants them for the name.
fn jwk(key: &PublicKey) -> Option<Value> {
    Some(match key {
        PublicKey::Shared(_) => return None,
        PublicKey::Ed25519(x) => json!({ "crv": "Ed25519", "kty": "OKP", "x": encode(x) }),
        PublicKey::P256(point) => {
            let (x, y) = point[1..].split_at(32);
            json!({ "crv": "P-256", "kty": "EC", "x": encode(x), "y": encode(y) })
        }
        PublicKey::Rsa { n, e } => json!({ "e": encode(e), "kty": "RSA", "n": encode(n) }),
    })
}

impl fmt::Debug for SigningKey {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "SigningKey({}, {})", self.0.public.algorithm(), self.id())
    }
}
