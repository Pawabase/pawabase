//! Random values, and comparing them without telling how close a guess was.

use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use ring::{
    digest,
    rand::{SecureRandom, SystemRandom},
};
use serde::{Serialize, Serializer};
use std::fmt;
use subtle::ConstantTimeEq;

/// A text to hand over once and never keep, such as a new API key. It does not show itself in
/// logs: ask for it with [`Secret::show`].
///
/// ```
/// let secret = ax1s_auth::Secret::random();
/// assert_eq!(format!("{secret:?}"), "Secret(…)");
/// assert_eq!(secret.show().len(), 43);
/// ```
#[derive(Clone, PartialEq, Eq)]
pub struct Secret(String);

impl Secret {
    /// 256 random bits, in letters that fit in a link.
    pub fn random() -> Self {
        Self(encode(&random::<32>()))
    }

    pub(crate) fn new(text: impl Into<String>) -> Self {
        Self(text.into())
    }

    /// The text itself.
    pub fn show(&self) -> &str {
        &self.0
    }

    /// The text itself, to keep.
    pub fn into_string(self) -> String {
        self.0
    }
}

impl fmt::Debug for Secret {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Secret(…)")
    }
}

/// Answers may hand it over.
impl Serialize for Secret {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(&self.0)
    }
}

/// Random bytes from the system.
///
/// # Panics
/// When the system has none, and nothing here could be safe.
pub(crate) fn random<const N: usize>() -> [u8; N] {
    let mut bytes = [0; N];
    SystemRandom::new().fill(&mut bytes).expect("the system gives random bytes");
    bytes
}

/// A random number below `limit`, each as likely.
pub(crate) fn below(limit: u64) -> u64 {
    let fair = u64::MAX - u64::MAX % limit;
    loop {
        let number = u64::from_le_bytes(random());
        if number < fair {
            return number % limit;
        }
    }
}

/// Random letters that nobody confuses: no `0`, `o`, `1`, `l` or `i`.
pub(crate) fn letters(count: usize) -> String {
    const EASY: &[u8] = b"abcdefghjkmnpqrstuvwxyz23456789";
    (0..count).map(|_| EASY[below(EASY.len() as u64) as usize] as char).collect()
}

/// Bytes in letters that fit in a link.
pub(crate) fn encode(bytes: &[u8]) -> String {
    URL_SAFE_NO_PAD.encode(bytes)
}

pub(crate) fn decode(text: &str) -> Option<Vec<u8>> {
    URL_SAFE_NO_PAD.decode(text.trim_end_matches('=')).ok()
}

pub(crate) fn sha256(bytes: impl AsRef<[u8]>) -> [u8; 32] {
    let mut out = [0; 32];
    out.copy_from_slice(digest::digest(&digest::SHA256, bytes.as_ref()).as_ref());
    out
}

/// Takes the same time wherever the first difference is.
pub(crate) fn same(a: impl AsRef<[u8]>, b: impl AsRef<[u8]>) -> bool {
    a.as_ref().ct_eq(b.as_ref()).into()
}

/// The name and secret of something that is asked for with one text: `prefix_` + 22 letters of
/// name + 43 of secret + 6 to tell a typing mistake. Only the hash of the secret is kept.
pub(crate) struct Ticket {
    pub id: String,
    pub hash: String,
}

const ID: usize = 22;
const SECRET: usize = 43;
const CHECK: usize = 6;

impl Ticket {
    /// A new one, and its text.
    pub fn new(prefix: &str) -> (Self, Secret) {
        Self::again(prefix, encode(&random::<16>()))
    }

    /// Another secret for the same name.
    pub fn again(prefix: &str, id: String) -> (Self, Secret) {
        let secret = Secret::random();
        let text = format!("{prefix}_{id}{}", secret.show());
        let hash = encode(&sha256(secret.show()));
        let check = encode(&sha256(&text));
        (Self { id, hash }, Secret(format!("{text}{}", &check[..CHECK])))
    }

    /// Reads the text. `None` when it cannot be one of ours, which needs no store to know.
    pub fn read(prefix: &str, text: &str) -> Option<Self> {
        let rest = text.strip_prefix(prefix)?.strip_prefix('_')?;
        if !rest.is_ascii() || rest.len() != ID + SECRET + CHECK {
            return None;
        }
        let (body, check) = text.split_at(text.len() - CHECK);
        if encode(&sha256(body))[..CHECK] != *check {
            return None;
        }
        let (id, secret) = rest[..ID + SECRET].split_at(ID);
        Some(Self { id: id.into(), hash: encode(&sha256(secret)) })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tickets_come_back_and_changed_ones_do_not() {
        let (made, text) = Ticket::new("ses");
        let read = Ticket::read("ses", text.show()).unwrap();
        assert_eq!((read.id, read.hash), (made.id.clone(), made.hash.clone()));
        assert!(Ticket::read("key", text.show()).is_none());
        for i in 0..text.show().len() {
            let mut bytes = text.show().as_bytes().to_vec();
            bytes[i] = if bytes[i] == b'x' { b'y' } else { b'x' };
            assert!(Ticket::read("ses", std::str::from_utf8(&bytes).unwrap()).is_none(), "{i}");
        }
        assert!(Ticket::read("ses", "ses_é").is_none());
        let (again, other) = Ticket::again("ses", made.id.clone());
        assert_eq!(again.id, made.id);
        assert_ne!(other, text);
    }

    #[test]
    fn numbers_stay_below() {
        let mut seen = [false; 7];
        for _ in 0..500 {
            seen[below(7) as usize] = true;
        }
        assert_eq!(seen, [true; 7]);
    }
}
