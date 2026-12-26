//! Sealing, hashing and random words.

use aes_gcm::{
    Aes256Gcm, Nonce,
    aead::{Aead, KeyInit, Payload},
};
use anyhow::{Result, anyhow};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use rand::RngCore;
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

/// Bytes in front of what is sealed: a random number that is never used twice.
const NONCE: usize = 12;
/// Bytes AES-GCM adds, by which it knows that nothing was changed.
const TAG: usize = 16;

/// Seals what must not be readable in the database: secrets, signing keys, tokens of others.
///
/// The key is made from `PAWABASE_SECRET`. Without that nothing sealed can be opened again.
#[derive(Clone)]
pub struct Seal(Aes256Gcm);

impl Seal {
    pub fn new(secret: &str) -> Self {
        let mut key = [0u8; 32];
        hkdf::Hkdf::<Sha256>::new(Some(b"pawabase"), secret.as_bytes())
            .expand(b"seal v1", &mut key)
            .expect("32 bytes fit");
        Self(Aes256Gcm::new(&key.into()))
    }

    /// `purpose` is part of the seal: what was sealed for one thing does not open as another, so
    /// nobody who can write to the database can put one secret in another's place.
    pub fn seal(&self, purpose: &str, plain: &[u8]) -> Vec<u8> {
        let mut nonce = [0u8; NONCE];
        rand::rng().fill_bytes(&mut nonce);
        let payload = Payload {
            msg: plain,
            aad: purpose.as_bytes(),
        };
        let mut sealed = nonce.to_vec();
        sealed.extend(
            self.0
                .encrypt(Nonce::from_slice(&nonce), payload)
                .expect("sealing cannot fail"),
        );
        sealed
    }

    /// The opposite of [`Seal::seal`], with the same `purpose`.
    pub fn open(&self, purpose: &str, sealed: &[u8]) -> Result<Vec<u8>> {
        if sealed.len() < NONCE + TAG {
            return Err(anyhow!("not something sealed"));
        }
        let (nonce, sealed) = sealed.split_at(NONCE);
        let payload = Payload {
            msg: sealed,
            aad: purpose.as_bytes(),
        };
        self.0
            .decrypt(Nonce::from_slice(nonce), payload)
            .map_err(|_| anyhow!("could not open a sealed value: was PAWABASE_SECRET changed?"))
    }
}

/// A random word that cannot be guessed: `bytes` of randomness, safe in an address.
pub fn word(bytes: usize) -> String {
    let mut raw = vec![0u8; bytes];
    rand::rng().fill_bytes(&mut raw);
    URL_SAFE_NO_PAD.encode(raw)
}

/// In hex. Good for finding a random word again without keeping it; never for a password, which
/// can be guessed.
pub fn sha256(text: &str) -> String {
    hex::encode(Sha256::digest(text.as_bytes()))
}

/// Whether two secrets are the same, in a time that does not tell how much of them is.
pub fn same(a: &str, b: &str) -> bool {
    a.as_bytes().ct_eq(b.as_bytes()).into()
}

/// Chooses the library TLS uses. Every program calls it first: what we depend on brings two of them,
/// and without a choice the first connection ends the program. Calling it again does nothing.
pub fn choose_tls() {
    let _ = rustls::crypto::ring::default_provider().install_default();
}
