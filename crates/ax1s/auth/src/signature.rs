//! Signed messages between servers.

use crate::{
    secret::{encode, same},
    store::now,
};
use ax1s_core::{Error, IntoDuration, Result};
use ring::hmac;
use std::time::Duration;

/// Signs what one server sends another, such as a webhook, and checks it.
///
/// ```
/// use ax1s_auth::Signature;
///
/// let signature = Signature::new("the secret that both know, of 32 letters")?;
/// let header = signature.sign(b"POST /hooks", b"{}"); // t=1766800000,v1=…
/// signature.check(b"POST /hooks", b"{}", &header)?;
/// assert!(signature.check(b"POST /hooks", b"{ }", &header).is_err());
/// # ax1s_core::Result::<()>::Ok(())
/// ```
///
/// The time is signed too, and after five minutes a message is too old to be sent again. Within
/// them it can be: give messages an id, and do nothing for one that you know.
#[derive(Clone)]
pub struct Signature {
    keys: Vec<hmac::Key>,
    age: Duration,
}

impl Signature {
    /// With a secret of at least 32 letters.
    pub fn new(secret: &str) -> Result<Self> {
        Self { keys: Vec::new(), age: Duration::from_secs(300) }.older(secret)
    }

    /// Also takes what was signed with this older secret.
    pub fn older(mut self, secret: &str) -> Result<Self> {
        if secret.len() < 32 {
            return Err(Error::internal("The secret of a signature needs at least 32 letters."));
        }
        self.keys.push(hmac::Key::new(hmac::HMAC_SHA256, secret.as_bytes()));
        Ok(self)
    }

    /// How old a message may be.
    #[track_caller]
    pub fn age(mut self, age: impl IntoDuration) -> Self {
        self.age = age.into_duration();
        self
    }

    fn mark(key: &hmac::Key, time: i64, about: &[u8], body: &[u8]) -> String {
        let mut context = hmac::Context::with_key(key);
        context.update(format!("{time}.{}.", about.len()).as_bytes());
        context.update(about);
        context.update(body);
        encode(context.sign().as_ref())
    }

    /// The header for a message. `about` is what else has to be as it was, such as the method and
    /// path, or nothing.
    pub fn sign(&self, about: &[u8], body: &[u8]) -> String {
        let time = now() / 1000;
        format!("t={time},v1={}", Self::mark(&self.keys[0], time, about, body))
    }

    /// Whether the header fits the message.
    pub fn check(&self, about: &[u8], body: &[u8], header: &str) -> Result {
        let mut parts = header.split(',').filter_map(|part| part.trim().split_once('='));
        let time = parts.clone().find(|(name, _)| *name == "t").and_then(|(_, t)| t.parse().ok());
        let time: i64 = time.unwrap_or(i64::MIN / 2);
        if (now() / 1000).abs_diff(time) > self.age.as_secs() {
            return Err(Error::unauthorized("This message is too old.").code("old_signature"));
        }
        let fits = parts.any(|(name, sent)| {
            let fits = |key| same(Self::mark(key, time, about, body), sent);
            name == "v1" && self.keys.iter().any(fits)
        });
        match fits {
            true => Ok(()),
            false => Err(Error::unauthorized("The signature is wrong.").code("wrong_signature")),
        }
    }
}
