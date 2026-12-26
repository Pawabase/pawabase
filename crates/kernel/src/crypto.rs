//! Sealing, hashing and random words.

use aes_gcm::{Aes256Gcm, Nonce, aead::{Aead, KeyInit, Payload}};
use anyhow::{Result, anyhow};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use rand::RngCore;
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;

#[derive(Clone)]
pub struct Seal(Aes256Gcm);
impl Seal {
    pub fn new(secret: &str) -> Self {
        let mut key = [0u8; 32];
        hkdf::Hkdf::<Sha256>::new(Some(b"pawabase"), secret.as_bytes()).expand(b"seal v1", &mut key).expect("32 bytes fit");
        Self(Aes256Gcm::new(&key.into()))
    }
    /// `purpose` is part of the seal: what was sealed for one thing does not open as another.
    pub fn seal(&self, purpose: &str, plain: &[u8]) -> Vec<u8> {
        let mut nonce = [0u8; 12];
        rand::rng().fill_bytes(&mut nonce);
        let mut out = nonce.to_vec();
        out.extend(self.0.encrypt(Nonce::from_slice(&nonce), Payload { msg: plain, aad: purpose.as_bytes() }).expect("sealing cannot fail"));
        out
    }
    pub fn open(&self, purpose: &str, sealed: &[u8]) -> Result<Vec<u8>> {
        if sealed.len() < 28 { return Err(anyhow!("not something sealed")); }
        self.0.decrypt(Nonce::from_slice(&sealed[..12]), Payload { msg: &sealed[12..], aad: purpose.as_bytes() })
            .map_err(|_| anyhow!("could not open a sealed value: was PAWABASE_SECRET changed?"))
    }
}
/// A random word that cannot be guessed: `bytes` of randomness, safe in an address.
pub fn word(bytes: usize) -> String { let mut raw = vec![0u8; bytes]; rand::rng().fill_bytes(&mut raw); URL_SAFE_NO_PAD.encode(raw) }
pub fn sha256(text: &str) -> String { hex::encode(Sha256::digest(text.as_bytes())) }
pub fn same(a: &str, b: &str) -> bool { a.as_bytes().ct_eq(b.as_bytes()).into() }
