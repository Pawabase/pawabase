//! Codes and links that are sent to someone, and work once.

use crate::{
    Key, Store, Throttle,
    secret::{Secret, below, encode, same, sha256},
    store::after,
};
use ax1s_core::{Error, IntoDuration, OrError, Result};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use std::time::Duration;

/// Short codes for an e-mail or a text message: `482913`.
///
/// ```
/// # tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
/// use ax1s_auth::{Codes, Key, Store};
///
/// let codes = Codes::new(&Store::memory(), &Key::random());
/// let code = codes.make("sign-in", "ada@example.com").await?;
/// // send it, and then:
/// codes.check("sign-in", "ada@example.com", code.show()).await?;
/// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
/// ```
///
/// A code is over after ten minutes, after five wrong tries, once it was used, and when there is
/// a new one. An address gets five in an hour. The store only has a hash made with your [`Key`],
/// since six digits are quickly guessed.
#[derive(Clone)]
pub struct Codes {
    store: Store,
    key: Key,
    sent: Throttle,
    digits: usize,
    time: Duration,
}

#[derive(Serialize, Deserialize)]
struct Kept {
    hash: String,
    tries: u32,
}

const TRIES: u32 = 5;

fn wrong() -> Error {
    Error::unauthorized("This code is wrong or too old.").code("wrong_code")
}

impl Codes {
    /// Codes with six digits that last ten minutes.
    pub fn new(store: &Store, key: &Key) -> Self {
        Self {
            store: store.clone(),
            key: key.clone(),
            sent: Throttle::new(store, "codes", 5, "1h"),
            digits: 6,
            time: Duration::from_secs(600),
        }
    }

    /// How long they are, from 6 to 12.
    pub fn digits(mut self, digits: usize) -> Self {
        self.digits = digits.clamp(6, 12);
        self
    }

    /// How long they last.
    #[track_caller]
    pub fn last(mut self, time: impl IntoDuration) -> Self {
        self.time = time.into_duration();
        self
    }

    /// How many an address can get, and in which time.
    #[track_caller]
    pub fn most(mut self, count: u32, time: impl IntoDuration) -> Self {
        self.sent = Throttle::new(&self.store, "codes", count, time);
        self
    }

    fn name(&self, purpose: &str, to: &str) -> String {
        let to = to.trim().to_lowercase();
        format!("code:{}", encode(&sha256(format!("{}:{purpose}{to}", purpose.len()))))
    }

    /// Makes one for a purpose and an address. The one before is over.
    pub async fn make(&self, purpose: &str, to: &str) -> Result<Secret> {
        self.sent.hit(&format!("{purpose} {to}")).await?;
        let code = format!("{:0width$}", below(10u64.pow(self.digits as u32)), width = self.digits);
        let name = self.name(purpose, to);
        let hash = encode(&self.key.mac("code", &[name.as_bytes(), code.as_bytes()]));
        self.store.put(&name, "", after(self.time), &Kept { hash, tries: 0 }).await?;
        Ok(Secret::new(code))
    }

    /// Whether it is the right one. It works once.
    pub async fn check(&self, purpose: &str, to: &str, code: &str) -> Result {
        let name = self.name(purpose, to);
        // As people type and paste them: `482 913`.
        let code: String = code.chars().filter(|c| !c.is_whitespace() && *c != '-').collect();
        loop {
            let (mut kept, record) = self.store.get::<Kept>(&name).await?.ok_or_else(wrong)?;
            if kept.tries >= TRIES {
                return Err(wrong());
            }
            // The try is counted before it is made: of many at once, five are looked at.
            kept.tries += 1;
            if !self.store.change(&record, &kept).await? {
                continue;
            }
            let parts: [&[u8]; 2] = [name.as_bytes(), code.as_bytes()];
            if !self.key.macs("code", &parts).any(|mac| same(encode(&mac), &kept.hash)) {
                return Err(wrong());
            }
            // Of two with the right code, one is let in.
            let mine = self.store.take::<Kept>(&name).await?;
            return match mine {
                Some(mine) if mine.hash == kept.hash => Ok(()),
                _ => Err(wrong()),
            };
        }
    }
}

/// Links that work once: to sign in, for a new password, for an invitation.
///
/// ```
/// # tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
/// use ax1s_auth::{Links, Store};
///
/// let links = Links::new(&Store::memory());
/// let token = links.make("new-password", "1h", &42).await?;
/// let url = format!("https://example.com/new-password#{}", token.show());
///
/// let user: i64 = links.open("new-password", token.show()).await?;
/// assert_eq!(user, 42);
/// assert!(links.open::<i64>("new-password", token.show()).await.is_err());
/// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
/// ```
///
/// Programs that look for viruses open the links in e-mails. So show a page with a button, and
/// use [`Links::open`] when it is pressed. For the page there is [`Links::look`].
#[derive(Clone)]
pub struct Links {
    store: Store,
}

impl Links {
    /// Links kept in this store.
    pub fn new(store: &Store) -> Self {
        Self { store: store.clone() }
    }

    fn name(purpose: &str, token: &str) -> String {
        format!("link:{}", encode(&sha256(format!("{}:{purpose}{token}", purpose.len()))))
    }

    /// Makes the token of a link, with something to remember for it.
    pub async fn make(
        &self,
        purpose: &str,
        time: impl IntoDuration,
        about: &impl Serialize,
    ) -> Result<Secret> {
        let ends = after(time.into_duration());
        let token = Secret::random();
        self.store.put(&Self::name(purpose, token.show()), "", ends, about).await?;
        Ok(token)
    }

    /// What was remembered. After this the link is over.
    pub async fn open<T: DeserializeOwned>(&self, purpose: &str, token: &str) -> Result<T> {
        old(self.store.take(&Self::name(purpose, token)).await?)
    }

    /// What was remembered. The link still works.
    pub async fn look<T: DeserializeOwned>(&self, purpose: &str, token: &str) -> Result<T> {
        old(self.store.get(&Self::name(purpose, token)).await?.map(|(about, _)| about))
    }
}

fn old<T>(found: Option<T>) -> Result<T> {
    found
        .or_unauthorized("This link was used already, or is too old.")
        .map_err(|error| error.code("old_link"))
}
