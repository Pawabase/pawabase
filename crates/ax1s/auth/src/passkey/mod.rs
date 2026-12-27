//! Passkeys (WebAuthn): signing in with a finger, a face or a security key.

mod cbor;
mod types;
mod verify;

pub use types::{NewPasskey, Passkey, PasskeyAnswer, UsedPasskey};

use crate::{
    Proof, Store,
    secret::{Secret, decode, encode, same, sha256},
    store::{FOREVER, after, now},
};
use ax1s_core::{Error, OrError, Result};
use serde_json::{Value, json};
use std::{sync::Arc, time::Duration};
use types::{Asked, Kept};
use verify::{Client, Cose, Said, unpack};

/// For your pages: `makePasskey(options)` and `usePasskey(options)` ask the browser, and give
/// what [`Passkeys::add`] and [`Passkeys::check`] take. A module without anything else.
pub const PASSKEY_JS: &str = include_str!("../../js/passkeys.js");

/// Passkeys: a pair of keys that a phone or laptop makes for one website. There is no password
/// that could leak, and a page that only looks like yours gets nothing.
///
/// ```no_run
/// # async fn run(answer: ax1s_auth::NewPasskey, other: ax1s_auth::PasskeyAnswer) -> ax1s_core::Result {
/// use ax1s_auth::{Passkeys, Store};
///
/// let passkeys = Passkeys::new(&Store::memory(), "example.com", "Example");
///
/// // Someone who is signed in adds one. The options go to `makePasskey` in the page:
/// let options = passkeys.begin(42, "ada@example.com").await?;
/// passkeys.add(42, answer, "My phone").await?;
///
/// // And signs in with it, without even a name. The options go to `usePasskey`:
/// let options = passkeys.ask(None).await?;
/// let used = passkeys.check(other).await?;
/// println!("{} came with {}", used.user, used.passkey.label);
/// # Ok(()) }
/// ```
///
/// Who made the device is not checked (attestation), which only matters when you hand out the
/// devices yourself.
#[derive(Clone)]
pub struct Passkeys(Arc<Inner>);

struct Inner {
    store: Store,
    domain: String,
    name: String,
    origins: Vec<String>,
}

const TIME: Duration = Duration::from_secs(300);

fn wrong(why: &'static str) -> Error {
    Error::unauthorized("This passkey did not work.").code("wrong_passkey").because(Why(why))
}

/// For the log: people cannot do much with it.
#[derive(Debug)]
struct Why(&'static str);

impl std::fmt::Display for Why {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.0)
    }
}

impl std::error::Error for Why {}

fn name(id: &str) -> String {
    // Hashed: an authenticator chooses it, up to 1,023 bytes.
    format!("passkey:{}", encode(&sha256(id)))
}

fn owner(user: &str) -> String {
    format!("passkey-of:{user}")
}

impl Passkeys {
    /// For a domain and all below it, without `https://`. The name is what people see.
    ///
    /// Pages may be on `https://domain` and `https://www.domain`; say so with
    /// [`Passkeys::origins`] when they are elsewhere. For trying it out, `localhost` works with
    /// any port.
    pub fn new(store: &Store, domain: &str, name: &str) -> Self {
        let origins = vec![format!("https://{domain}"), format!("https://www.{domain}")];
        Self(Arc::new(Inner {
            store: store.clone(),
            domain: domain.into(),
            name: name.into(),
            origins,
        }))
    }

    /// Where your pages are: `https://app.example.com`. Also `android:apk-key-hash:…` for an app.
    pub fn origins<T: Into<String>>(self, origins: impl IntoIterator<Item = T>) -> Self {
        let Inner { store, domain, name, .. } = &*self.0;
        let origins =
            origins.into_iter().map(|one| one.into().trim_end_matches('/').to_owned()).collect();
        let (store, domain, name) = (store.clone(), domain.clone(), name.clone());
        Self(Arc::new(Inner { store, domain, name, origins }))
    }

    /// Questions for a user who is signed in and wants to add one. `account` is what they see
    /// when they choose, such as their e-mail.
    pub async fn begin(&self, user: impl ToString, account: &str) -> Result<Value> {
        let user = user.to_string();
        if user.is_empty() || user.len() > 64 {
            return Err(Error::internal("For passkeys, the id of a user has 1 to 64 bytes."));
        }
        let have = self.list(&user).await?;
        let challenge = self.question(&Asked { new: true, user: Some(user.clone()) }).await?;
        let kinds = [-8, -7, -257].map(|alg| json!({ "type": "public-key", "alg": alg }));
        Ok(json!({
            "challenge": challenge,
            "rp": { "id": self.0.domain, "name": self.0.name },
            "user": { "id": encode(user.as_bytes()), "name": account, "displayName": account },
            "pubKeyCredParams": kinds,
            "timeout": TIME.as_millis() as u64,
            "attestation": "none",
            "excludeCredentials": descriptors(&have),
            "authenticatorSelection": { "residentKey": "required", "requireResidentKey": true,
                "userVerification": "preferred" },
        }))
    }

    async fn question(&self, asked: &Asked) -> Result<Secret> {
        let challenge = Secret::random();
        let name = format!("challenge:{}", challenge.show());
        self.0.store.put(&name, "", after(TIME), asked).await?;
        Ok(challenge)
    }

    /// Whether the browser answers a question of ours, on a page of ours. It is asked once.
    async fn answered(&self, client: &str, new: bool) -> Result<(Vec<u8>, Asked)> {
        let bytes = decode(client).ok_or_else(|| wrong("the client data is not base64"))?;
        let client: Client =
            serde_json::from_slice(&bytes).map_err(|_| wrong("the client data is not JSON"))?;
        if client.kind != if new { "webauthn.create" } else { "webauthn.get" } {
            return Err(wrong("it answers another question"));
        }
        if client.cross_origin || !self.ours(&client.origin) {
            return Err(wrong("the page is not one of `origins`"));
        }
        let asked: Option<Asked> =
            self.0.store.take(&format!("challenge:{}", client.challenge)).await?;
        match asked {
            Some(asked) if asked.new == new => Ok((bytes, asked)),
            _ => Err(wrong("the question is too old, or was answered already")),
        }
    }

    fn ours(&self, origin: &str) -> bool {
        let local = self.0.domain == "localhost"
            && origin.strip_prefix("http://localhost").is_some_and(|port| {
                port.is_empty()
                    || port.strip_prefix(':').is_some_and(|port| port.parse::<u16>().is_ok())
            });
        local || self.0.origins.iter().any(|one| one == origin)
    }

    fn said<'a>(&self, bytes: &'a [u8]) -> Result<Said<'a>> {
        let said = Said::read(bytes).ok_or_else(|| wrong("the authenticator data is broken"))?;
        if !same(said.domain, sha256(&self.0.domain)) {
            return Err(wrong("it is for another domain"));
        }
        if !said.present {
            return Err(wrong("nobody touched it"));
        }
        Ok(said)
    }

    /// Keeps a new one for this user, who is signed in.
    pub async fn add(
        &self,
        user: impl ToString,
        answer: NewPasskey,
        label: &str,
    ) -> Result<Passkey> {
        let user = user.to_string();
        let (_, asked) = self.answered(&answer.response.client, true).await?;
        if asked.user.as_ref() != Some(&user) {
            return Err(wrong("someone else was asked"));
        }
        let object = decode(&answer.response.attestation_object);
        let object = object.ok_or_else(|| wrong("the attestation is not base64"))?;
        let said = self.said(unpack(&object).ok_or_else(|| wrong("the attestation is broken"))?)?;
        let new = said.new.ok_or_else(|| wrong("there is no key of a kind that we take"))?;
        let id = encode(new.id);
        if new.id.len() > 1023 || id != answer.id.trim_end_matches('=') {
            return Err(wrong("the ids do not fit"));
        }
        let mut transports = answer.response.transports;
        transports.truncate(8);
        transports.retain(|one| one.len() <= 32);
        let passkey = Passkey {
            id: id.clone(),
            user,
            label: label.into(),
            created: now(),
            used: None,
            can_move: said.can_move,
            transports,
        };
        let kept = Kept { key: new.key.to_text(), count: said.count, passkey };
        let owner = owner(&kept.passkey.user);
        if !self.0.store.add(&name(&id), &owner, FOREVER, &kept).await? {
            return Err(Error::conflict("This passkey is here already.").code("known_passkey"));
        }
        Ok(kept.passkey)
    }

    /// Questions for someone who signs in. With a user, one of theirs has to answer: as a second
    /// proof. Without, whoever has one can come.
    pub async fn ask(&self, user: Option<&str>) -> Result<Value> {
        let have = match user {
            Some(user) => self.list(user).await?,
            None => Vec::new(),
        };
        let challenge = self.question(&Asked { new: false, user: user.map(Into::into) }).await?;
        Ok(json!({
            "challenge": challenge,
            "rpId": self.0.domain,
            "timeout": TIME.as_millis() as u64,
            "userVerification": "preferred",
            "allowCredentials": descriptors(&have),
        }))
    }

    /// Who it is.
    pub async fn check(&self, answer: PasskeyAnswer) -> Result<UsedPasskey> {
        let (client, asked) = self.answered(&answer.response.client, false).await?;
        let id = answer.id.trim_end_matches('=');
        let found = self.0.store.get::<Kept>(&name(id)).await?;
        let (mut kept, record) = found
            .or_unauthorized("We do not know this passkey. It may have been removed.")
            .map_err(|error| error.code("unknown_passkey"))?;
        let user = kept.passkey.user.clone();
        if asked.user.is_some_and(|asked| asked != user) {
            return Err(wrong("someone else was asked"));
        }
        let handle = answer.response.user_handle.filter(|handle| !handle.is_empty());
        if handle.is_some_and(|handle| decode(&handle).as_deref() != Some(user.as_bytes())) {
            return Err(wrong("it was made for another user"));
        }

        let data = decode(&answer.response.authenticator_data);
        let data = data.ok_or_else(|| wrong("the authenticator data is not base64"))?;
        let said = self.said(&data)?;
        let signed = decode(&answer.response.signature);
        let signed = signed.ok_or_else(|| wrong("the signature is not base64"))?;
        let key = Cose::from_text(&kept.key).or_unavailable("A passkey cannot be read.")?;
        if !key.check(&[&data[..], &sha256(client)].concat(), &signed) {
            return Err(wrong("the signature is wrong"));
        }
        // Some count how often they were used. One that counts back was copied.
        if (said.count > 0 || kept.count > 0) && said.count <= kept.count {
            tracing::warn!(user, "a passkey counts back: it may have been copied");
            return Err(wrong("it counts back"));
        }
        let proof = if said.verified { Proof::Passkey } else { Proof::Touch };
        (kept.count, kept.passkey.used) = (said.count, Some(now()));
        if !self.0.store.change(&record, &kept).await? {
            return Err(wrong("it was used elsewhere at the same time"));
        }
        kept.passkey.id = id.into();
        Ok(UsedPasskey { user, passkey: kept.passkey, proof })
    }

    /// Those of a user, the newest first.
    pub async fn list(&self, user: impl ToString) -> Result<Vec<Passkey>> {
        let found = self.0.store.list::<Kept>(&owner(&user.to_string())).await?;
        let mut list: Vec<Passkey> = found.into_iter().map(|(kept, _)| kept.passkey).collect();
        list.sort_by_key(|passkey| std::cmp::Reverse(passkey.created));
        Ok(list)
    }

    /// Removes one of this user's, and says whether there was one.
    pub async fn remove(&self, user: impl ToString, id: &str) -> Result<bool> {
        match self.0.store.get::<Kept>(&name(id)).await? {
            Some((kept, _)) if kept.passkey.user == user.to_string() => {
                self.0.store.remove(&name(id)).await
            }
            _ => Ok(false),
        }
    }
}

fn descriptors(list: &[Passkey]) -> Vec<Value> {
    let one = |passkey: &Passkey| json!({ "type": "public-key", "id": passkey.id, "transports": passkey.transports });
    list.iter().map(one).collect()
}
