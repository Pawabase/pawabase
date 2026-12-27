//! The secret of the app, from which every other one is made.

use crate::secret::{decode, encode, random, sha256};
use ax1s_core::{Error, OrError, Result};
use ring::{aead, hkdf, hmac};
use std::{fmt, sync::Arc};

/// The secret of your app. Keep it in the environment, not in the code, and the same on all
/// servers.
///
/// What is kept in the store and could be guessed or used is locked with it: short codes, and the
/// secrets of authenticator apps. Whoever steals the database cannot use them without it.
///
/// ```
/// use ax1s_auth::Key;
///
/// let key = Key::new("a text of at least 32 letters that nobody knows")?;
/// // A new one, while what the old one locked still opens:
/// let key = Key::new("another text of at least 32 letters, made today")?
///     .older("a text of at least 32 letters that nobody knows")?;
/// # ax1s_core::Result::<()>::Ok(())
/// ```
#[derive(Clone)]
pub struct Key {
    /// The first locks. All of them open.
    keys: Arc<[One]>,
}

#[derive(Clone)]
struct One {
    /// Says which key locked something, and nothing about the key.
    id: [u8; 4],
    root: hkdf::Prk,
}

struct Length(usize);

impl hkdf::KeyType for Length {
    fn len(&self) -> usize {
        self.0
    }
}

impl One {
    fn new(text: &str) -> Result<Self> {
        if text.len() < 32 {
            return Err(Error::internal(
                "The key of ax1s-auth needs at least 32 letters. Make one with \
                 `openssl rand -base64 32`.",
            ));
        }
        let root = hkdf::Salt::new(hkdf::HKDF_SHA256, b"ax1s-auth").extract(text.as_bytes());
        let mut one = Self { id: [0; 4], root };
        let id: [u8; 32] = one.derive("id");
        one.id.copy_from_slice(&id[..4]);
        Ok(one)
    }

    /// A key for one purpose. Knowing one says nothing about the others.
    fn derive<const N: usize>(&self, purpose: &str) -> [u8; N] {
        let mut out = [0; N];
        self.root
            .expand(&[purpose.as_bytes()], Length(N))
            .and_then(|okm| okm.fill(&mut out))
            .expect("a short key can always be derived");
        out
    }

    fn mac(&self, purpose: &str, parts: &[&[u8]]) -> [u8; 32] {
        let key = hmac::Key::new(hmac::HMAC_SHA256, &self.derive::<32>(purpose));
        let mut context = hmac::Context::with_key(&key);
        for part in parts {
            // The length in front, so that `ab` + `c` is not `a` + `bc`.
            context.update(&(part.len() as u64).to_le_bytes());
            context.update(part);
        }
        let mut out = [0; 32];
        out.copy_from_slice(context.sign().as_ref());
        out
    }

    fn cipher(&self, purpose: &str) -> aead::LessSafeKey {
        let key = aead::UnboundKey::new(&aead::AES_256_GCM, &self.derive::<32>(purpose));
        aead::LessSafeKey::new(key.expect("the key has 32 bytes"))
    }
}

impl Key {
    /// From a text of at least 32 letters.
    pub fn new(text: &str) -> Result<Self> {
        Ok(Self { keys: [One::new(text)?].into() })
    }

    /// From a variable of the environment.
    pub fn env(name: &str) -> Result<Self> {
        let text = std::env::var(name)
            .map_err(|_| Error::internal(format!("{name} is not set. ax1s-auth needs a key.")))?;
        Self::new(&text)
    }

    /// One that is forgotten when the program ends, for trying things out and for tests.
    pub fn random() -> Self {
        Self::new(&encode(&random::<32>())).expect("43 letters are enough")
    }

    /// Also opens what this older key locked.
    pub fn older(self, text: &str) -> Result<Self> {
        let mut keys = self.keys.to_vec();
        keys.push(One::new(text)?);
        Ok(Self { keys: keys.into() })
    }

    /// A hash that only this app can make.
    pub(crate) fn mac(&self, purpose: &str, parts: &[&[u8]]) -> [u8; 32] {
        self.keys[0].mac(purpose, parts)
    }

    /// The same with every key, the newest first.
    pub(crate) fn macs<'a>(
        &'a self,
        purpose: &'a str,
        parts: &'a [&'a [u8]],
    ) -> impl Iterator<Item = [u8; 32]> + 'a {
        self.keys.iter().map(move |key| key.mac(purpose, parts))
    }

    /// Which key is in use now.
    #[cfg(feature = "password")]
    pub(crate) fn id(&self) -> String {
        encode(&self.keys[0].id)
    }

    /// The hash by the key with this id.
    #[cfg(feature = "password")]
    pub(crate) fn mac_by(&self, id: &str, purpose: &str, parts: &[&[u8]]) -> Option<[u8; 32]> {
        let key = self.keys.iter().find(|key| encode(&key.id) == id)?;
        Some(key.mac(purpose, parts))
    }

    /// Locks bytes. They only open with the same purpose and `about`, so what was locked for one
    /// user cannot be moved to another.
    pub(crate) fn seal(&self, purpose: &str, about: &str, bytes: &[u8]) -> String {
        let nonce: [u8; 12] = random();
        let mut body = bytes.to_vec();
        let one = &self.keys[0];
        one.cipher(purpose)
            .seal_in_place_append_tag(
                aead::Nonce::assume_unique_for_key(nonce),
                aead::Aad::from(sha256(about)),
                &mut body,
            )
            .expect("this is far from the longest message");
        encode(&[&one.id[..], &nonce, &body].concat())
    }

    /// Opens what [`Key::seal`] locked.
    pub(crate) fn open(&self, purpose: &str, about: &str, text: &str) -> Result<Vec<u8>> {
        let open = || {
            let bytes = decode(text)?;
            let (id, rest) = bytes.split_at_checked(4)?;
            let (nonce, body) = rest.split_at_checked(12)?;
            let nonce = aead::Nonce::try_assume_unique_for_key(nonce).ok()?;
            let key = self.keys.iter().find(|key| key.id == id)?.cipher(purpose);
            let mut body = body.to_vec();
            let plain = key.open_in_place(nonce, aead::Aad::from(sha256(about)), &mut body);
            Some(plain.ok()?.to_vec())
        };
        open().or_error(
            ax1s_core::Kind::Internal,
            "Something was locked with another key. Add the old one with `Key::older`.",
        )
    }
}

impl fmt::Debug for Key {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Key(…)")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const OLD: &str = "a text of at least 32 letters that nobody knows";
    const NEW: &str = "another text of at least 32 letters, made today";

    #[test]
    fn opens_only_what_is_ours() -> Result {
        let old = Key::new(OLD)?;
        let locked = old.seal("totp", "ada", b"hello");
        assert_eq!(old.open("totp", "ada", &locked)?, b"hello");
        assert!(old.open("totp", "bob", &locked).is_err());
        assert!(old.open("other", "ada", &locked).is_err());
        assert!(old.open("totp", "ada", &locked[1..]).is_err());
        assert!(Key::new(NEW)?.open("totp", "ada", &locked).is_err());
        assert_eq!(Key::new(NEW)?.older(OLD)?.open("totp", "ada", &locked)?, b"hello");
        Ok(())
    }

    #[test]
    fn hashes_know_where_each_part_ends() {
        let key = Key::random();
        assert_ne!(key.mac("a", &[b"ab", b"c"]), key.mac("a", &[b"a", b"bc"]));
        assert!(Key::new("short").is_err());
    }
}
