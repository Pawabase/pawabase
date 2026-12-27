//! The checks themselves, for those who keep passkeys and questions in a place of their own.

use super::{
    types::{NewPasskey, PasskeyAnswer},
    verify::{Client, Cose, Said, unpack},
    wrong,
};
use crate::secret::{decode, encode, same, sha256};
use ax1s_core::{OrError, Result};

/// Checks passkeys for a website, and keeps nothing: neither the passkeys nor the questions that
/// were asked. [`Passkeys`](super::Passkeys) does all of it; this is for when they are to be in
/// your own tables.
///
/// - Make a [`Secret::random`](crate::Secret::random) for each question, send it as `challenge`,
///   and give it here with the answer, once.
/// - Keep the `key` and `count` of a [`ReadPasskey`], and the new count after each use.
#[derive(Debug, Clone)]
pub struct PasskeySite {
    pub(super) domain: String,
    pub(super) origins: Vec<String>,
}

/// A new passkey whose answer was right.
#[derive(Debug, Clone)]
pub struct ReadPasskey {
    /// Its name, in base64.
    pub id: String,
    /// The public key, for [`PasskeySite::used`].
    pub key: String,
    /// How often it was used, as far as it counts.
    pub count: u32,
    /// A finger, a face or a PIN was asked for.
    pub verified: bool,
    /// It can move with its owner to other devices.
    pub can_move: bool,
    /// It is on more than one device, or in a backup.
    pub moved: bool,
    /// How the browser can reach it.
    pub transports: Vec<String>,
}

/// A passkey that was used, and whose answer was right.
#[derive(Debug, Clone, Copy)]
pub struct CheckedPasskey {
    /// Keep this in place of the old one.
    pub count: u32,
    /// A finger, a face or a PIN was asked for.
    pub verified: bool,
    /// It is on more than one device, or in a backup.
    pub moved: bool,
}

impl PasskeySite {
    /// For a domain and all below it, without `https://`, and the addresses its pages are at:
    /// `https://app.example.com`. For `localhost`, any port is right.
    pub fn new<T: Into<String>>(domain: &str, origins: impl IntoIterator<Item = T>) -> Self {
        let plain = |one: T| one.into().trim_end_matches('/').to_owned();
        Self { domain: domain.into(), origins: origins.into_iter().map(plain).collect() }
    }

    /// Whether the browser answers a question for this, on a page of ours. The question itself is
    /// not looked at yet.
    pub(super) fn client(&self, client: &str, new: bool) -> Result<(Vec<u8>, Client)> {
        let bytes = decode(client).ok_or_else(|| wrong("the client data is not base64"))?;
        let client: Client =
            serde_json::from_slice(&bytes).map_err(|_| wrong("the client data is not JSON"))?;
        if client.kind != if new { "webauthn.create" } else { "webauthn.get" } {
            return Err(wrong("it answers another question"));
        }
        if client.cross_origin || !self.ours(&client.origin) {
            return Err(wrong("the page is not one of `origins`"));
        }
        Ok((bytes, client))
    }

    fn answered(&self, client: &str, new: bool, challenge: &str) -> Result<Vec<u8>> {
        let (bytes, client) = self.client(client, new)?;
        if !same(client.challenge.trim_end_matches('='), challenge) {
            return Err(wrong("it answers another question"));
        }
        Ok(bytes)
    }

    fn ours(&self, origin: &str) -> bool {
        let local = self.domain == "localhost"
            && origin.strip_prefix("http://localhost").is_some_and(|port| {
                port.is_empty()
                    || port.strip_prefix(':').is_some_and(|port| port.parse::<u16>().is_ok())
            });
        local || self.origins.iter().any(|one| one == origin)
    }

    fn said<'a>(&self, bytes: &'a [u8]) -> Result<Said<'a>> {
        let said = Said::read(bytes).ok_or_else(|| wrong("the authenticator data is broken"))?;
        if !same(said.domain, sha256(&self.domain)) {
            return Err(wrong("it is for another domain"));
        }
        if !said.present {
            return Err(wrong("nobody touched it"));
        }
        Ok(said)
    }

    /// Reads a new passkey, when it answers this question.
    pub fn made(&self, answer: &NewPasskey, challenge: &str) -> Result<ReadPasskey> {
        self.answered(&answer.response.client, true, challenge)?;
        self.read(answer)
    }

    /// The same, when the question was looked at already.
    pub(super) fn read(&self, answer: &NewPasskey) -> Result<ReadPasskey> {
        let object = decode(&answer.response.attestation_object);
        let object = object.ok_or_else(|| wrong("the attestation is not base64"))?;
        let said = self.said(unpack(&object).ok_or_else(|| wrong("the attestation is broken"))?)?;
        let new = said.new.ok_or_else(|| wrong("there is no key of a kind that we take"))?;
        let id = encode(new.id);
        if new.id.len() > 1023 || id != answer.id.trim_end_matches('=') {
            return Err(wrong("the ids do not fit"));
        }
        let mut transports = answer.response.transports.clone();
        transports.truncate(8);
        transports.retain(|one| one.len() <= 32);
        Ok(ReadPasskey {
            id,
            key: new.key.to_text(),
            count: said.count,
            verified: said.verified,
            can_move: said.can_move,
            moved: said.moved,
            transports,
        })
    }

    /// Checks one that was used, against the key and the count you kept of it. Whose it is, you
    /// know from [`PasskeyAnswer::id`]; look at [`PasskeyAnswer::user`] too.
    pub fn used(
        &self,
        answer: &PasskeyAnswer,
        challenge: &str,
        key: &str,
        count: u32,
    ) -> Result<CheckedPasskey> {
        let client = self.answered(&answer.response.client, false, challenge)?;
        self.check(answer, &client, key, count)
    }

    pub(super) fn check(
        &self,
        answer: &PasskeyAnswer,
        client: &[u8],
        key: &str,
        count: u32,
    ) -> Result<CheckedPasskey> {
        let data = decode(&answer.response.authenticator_data);
        let data = data.ok_or_else(|| wrong("the authenticator data is not base64"))?;
        let said = self.said(&data)?;
        let signed = decode(&answer.response.signature);
        let signed = signed.ok_or_else(|| wrong("the signature is not base64"))?;
        let key = Cose::from_text(key).or_unavailable("A passkey cannot be read.")?;
        if !key.check(&[&data[..], &sha256(client)].concat(), &signed) {
            return Err(wrong("the signature is wrong"));
        }
        // Some count how often they were used. One that counts back was copied.
        if (said.count > 0 || count > 0) && said.count <= count {
            tracing::warn!("a passkey counts back: it may have been copied");
            return Err(wrong("it counts back"));
        }
        Ok(CheckedPasskey { count: said.count, verified: said.verified, moved: said.moved })
    }
}
