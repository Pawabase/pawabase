//! Signing in a device that has no keyboard, with another that is signed in.

use crate::{
    Store, Throttle,
    secret::{Secret, encode, letters, sha256},
    store::after,
};
use ax1s_core::{Error, IntoDuration, OrError, Result};
use serde::{Deserialize, Serialize};
use std::time::Duration;

/// Signs in a television, a command line or a new laptop: it shows a short code or a picture, and
/// someone who is signed in elsewhere says yes.
///
/// ```
/// # tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
/// use ax1s_auth::{Pairing, Store};
///
/// let pairing = Pairing::new(&Store::memory());
/// // The new device shows `code` and keeps `token`:
/// let new = pairing.begin("Living room TV").await?;
/// assert_eq!(pairing.done(new.token.show()).await?, None); // not yet: it asks again soon
///
/// // On the phone, where 42 is signed in. Show what it is, and ask:
/// assert_eq!(pairing.look(42, new.code.show()).await?, "Living room TV");
/// pairing.allow(42, new.code.show()).await?;
///
/// assert_eq!(pairing.done(new.token.show()).await?.as_deref(), Some("42"));
/// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
/// ```
#[derive(Clone)]
pub struct Pairing {
    store: Store,
    guesses: Throttle,
    time: Duration,
}

/// What the new device gets.
#[derive(Debug, Clone, Serialize)]
pub struct NewDevice {
    /// To show: `kd7m-x4pq`.
    pub code: Secret,
    /// To keep, and to ask with whether it is done.
    pub token: Secret,
}

#[derive(Serialize, Deserialize)]
struct Asked {
    about: String,
    /// Where the answer goes.
    answer: String,
}

#[derive(Serialize, Deserialize)]
struct Waiting {
    user: Option<String>,
}

fn asked(code: &str) -> String {
    let code: String = code.chars().filter(char::is_ascii_alphanumeric).collect();
    format!("pair:{}", encode(&sha256(code.to_lowercase())))
}

fn waiting(token: &str) -> String {
    format!("paired:{}", encode(&sha256(token)))
}

impl Pairing {
    /// There are ten minutes to say yes.
    pub fn new(store: &Store) -> Self {
        Self {
            store: store.clone(),
            guesses: Throttle::new(store, "pairing", 10, "10m"),
            time: Duration::from_secs(600),
        }
    }

    /// How long there is to say yes.
    #[track_caller]
    pub fn last(mut self, time: impl IntoDuration) -> Self {
        self.time = time.into_duration();
        self
    }

    /// For the new device. `about` is shown to whoever is asked.
    pub async fn begin(&self, about: &str) -> Result<NewDevice> {
        let token = Secret::random();
        let answer = waiting(token.show());
        let ends = after(self.time);
        self.store.put(&answer, "", ends, &Waiting { user: None }).await?;
        loop {
            let code = letters(8);
            let ask = Asked { about: about.into(), answer: answer.clone() };
            // Another device may have the same code.
            if self.store.add(&asked(&code), "", ends, &ask).await? {
                let code = Secret::new(format!("{}-{}", &code[..4], &code[4..]));
                return Ok(NewDevice { code, token });
            }
        }
    }

    /// Which device shows this code. Ask the user whether they really want this: someone may have
    /// sent them the code.
    pub async fn look(&self, user: impl ToString, code: &str) -> Result<String> {
        self.guesses.hit(&user.to_string()).await?;
        let found = self.store.get::<Asked>(&asked(code)).await?;
        found.map(|(asked, _)| asked.about).ok_or_else(unknown)
    }

    /// Signs the device in as this user.
    pub async fn allow(&self, user: impl ToString, code: &str) -> Result {
        let user = user.to_string();
        self.guesses.hit(&user).await?;
        let ask: Asked = self.store.take(&asked(code)).await?.ok_or_else(unknown)?;
        let found = self.store.get::<Waiting>(&ask.answer).await?;
        let (_, record) = found.ok_or_else(unknown)?;
        match self.store.change(&record, &Waiting { user: Some(user) }).await? {
            true => Ok(()),
            false => Err(unknown()),
        }
    }

    /// For the new device, every few seconds: the user, once someone said yes. It works once.
    pub async fn done(&self, token: &str) -> Result<Option<String>> {
        let name = waiting(token);
        let (found, _) = self
            .store
            .get::<Waiting>(&name)
            .await?
            .or_unauthorized("Nobody said yes in time. Begin again.")
            .map_err(|error| error.code("old_code"))?;
        match found.user {
            // Of two who ask at once, one gets it.
            Some(_) => Ok(self.store.take::<Waiting>(&name).await?.and_then(|found| found.user)),
            None => Ok(None),
        }
    }
}

fn unknown() -> Error {
    Error::not_found("No device shows this code, or not any more.").code("unknown_code")
}
