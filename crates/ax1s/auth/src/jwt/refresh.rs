//! Getting a new short token with a longer one.

use crate::{
    Claims, Grants, Key, Tokens,
    secret::{Secret, encode, random, same},
    store::{Store, after, now},
};
use ax1s_core::{Error, IntoDuration, Result};
use serde::{Deserialize, Serialize};
use std::time::Duration;

/// A short token to use and a long one to get the next.
#[derive(Debug, Clone, Serialize)]
pub struct Pair {
    /// Goes with every request: `Authorization: Bearer …`.
    pub access_token: Secret,
    /// Works once, and gives the next pair.
    pub refresh_token: Secret,
    /// How many seconds the first lasts.
    pub expires_in: u64,
    /// Always `Bearer`.
    pub token_type: &'static str,
}

#[derive(Serialize, Deserialize)]
struct Family {
    user: String,
    grants: Grants,
    /// Which refresh token is the one that works.
    turn: u64,
    /// When it was made, in milliseconds.
    turned: i64,
}

/// Short tokens that are checked without a store, and long ones that get new short ones.
///
/// ```
/// # tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
/// use ax1s_auth::{Key, Refresh, SigningKey, Store, Tokens};
///
/// let tokens = Tokens::new("https://api.example.com", SigningKey::p256());
/// let refresh = Refresh::new(&Store::memory(), &Key::random(), &tokens);
///
/// let pair = refresh.start(42, ["posts:read"]).await?;
/// let next = refresh.next(pair.refresh_token.show()).await?;
/// assert_eq!(tokens.check(next.access_token.show())?.sub, "42");
/// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
/// ```
///
/// Every refresh token works once. When one comes back later, someone has a copy, and all that
/// came from the same sign-in is over. Two at the same moment, such as two tabs, are no thieves:
/// within ten seconds the second only gets a 409, and uses what the first got.
#[derive(Clone)]
pub struct Refresh {
    store: Store,
    key: Key,
    tokens: Tokens,
    short: Duration,
    long: Duration,
}

const TOGETHER: i64 = 10_000;

fn name(id: &str) -> String {
    format!("refresh:{id}")
}

fn wrong() -> Error {
    Error::unauthorized("Sign in again.").code("wrong_token")
}

impl Refresh {
    /// Short ones last 10 minutes, long ones 30 days after the last use.
    pub fn new(store: &Store, key: &Key, tokens: &Tokens) -> Self {
        Self {
            store: store.clone(),
            key: key.clone(),
            tokens: tokens.clone(),
            short: Duration::from_secs(600),
            long: Duration::from_secs(30 * 24 * 3600),
        }
    }

    /// How long the short and the long ones last.
    #[track_caller]
    pub fn last(mut self, short: impl IntoDuration, long: impl IntoDuration) -> Self {
        (self.short, self.long) = (short.into_duration(), long.into_duration());
        self
    }

    /// The first pair, for someone who just signed in.
    pub async fn start(&self, user: impl ToString, may: impl Into<Grants>) -> Result<Pair> {
        let id = encode(&random::<16>());
        let family = Family { user: user.to_string(), grants: may.into(), turn: 0, turned: now() };
        let ends = after(self.long);
        self.store.put(&name(&id), &name(&family.user), ends, &family).await?;
        self.pair(&id, &family)
    }

    fn sign(&self, id: &str, turn: u64) -> impl Iterator<Item = [u8; 32]> {
        let parts = [id.as_bytes().to_vec(), turn.to_le_bytes().to_vec()];
        let parts = [&parts[0][..], &parts[1][..]];
        self.key.macs("refresh", &parts).collect::<Vec<_>>().into_iter()
    }

    fn pair(&self, id: &str, family: &Family) -> Result<Pair> {
        let claims = Claims::of(&family.user).grants(family.grants.iter()).with("sid", id);
        let mark = self.sign(id, family.turn).next().unwrap_or_default();
        Ok(Pair {
            access_token: self.tokens.make(claims, self.short)?,
            refresh_token: Secret::new(format!("{id}.{}.{}", family.turn, encode(&mark))),
            expires_in: self.short.as_secs(),
            token_type: "Bearer",
        })
    }

    /// The next pair. The token that was given is over.
    pub async fn next(&self, token: &str) -> Result<Pair> {
        let read = || {
            let mut parts = token.split('.');
            let (id, turn, mark) = (parts.next()?, parts.next()?, parts.next()?);
            let turn: u64 = turn.parse().ok()?;
            // Only what we made gets further: nobody else can end a family.
            let ours = self.sign(id, turn).any(|wanted| same(encode(&wanted), mark));
            (ours && parts.next().is_none()).then(|| (id.to_owned(), turn))
        };
        let (id, turn) = read().ok_or_else(wrong)?;
        let found = self.store.get::<Family>(&name(&id)).await?;
        let (mut family, mut record) = found.ok_or_else(wrong)?;
        let raced = || Err(Error::conflict("This token was just used.").code("just_used"));
        if family.turn != turn {
            if turn + 1 == family.turn && now() - family.turned < TOGETHER {
                return raced();
            }
            tracing::warn!(user = family.user, "a refresh token came back: its family is over");
            self.store.remove(&name(&id)).await?;
            return Err(wrong().code("stolen_token"));
        }
        (family.turn, family.turned, record.ends) = (turn + 1, now(), after(self.long));
        if !self.store.change(&record, &family).await? {
            return raced();
        }
        self.pair(&id, &family)
    }

    /// Ends what came from this sign-in: `sid` in the short token says which. A short token that
    /// is out there still works until it is over.
    pub async fn end(&self, id: &str) -> Result<bool> {
        self.store.remove(&name(id)).await
    }

    /// Ends all of a user's, and says how many.
    pub async fn end_all(&self, user: impl ToString) -> Result<usize> {
        self.store.remove_all(&name(&user.to_string()), None).await
    }
}
