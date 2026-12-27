//! API keys, for programs.

use crate::{
    Grants,
    secret::{Secret, Ticket, same},
    store::{FOREVER, Store, after, now},
};
use ax1s_core::{Error, Result};
use serde::{Deserialize, Serialize};
use std::time::Duration;

/// What is known about an API key. The key itself is not kept.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ApiKey {
    /// Its name in the store. This is no secret.
    #[serde(default)]
    pub id: String,
    /// Whose it is.
    pub user: String,
    /// What they call it.
    pub label: String,
    /// What it may do.
    pub grants: Grants,
    /// When it was made, in milliseconds since 1970.
    pub created: i64,
    /// When it was used last, to about a minute.
    pub used: Option<i64>,
    /// When it is over.
    pub ends: Option<i64>,
}

#[derive(Serialize, Deserialize)]
struct Kept {
    hash: String,
    #[serde(flatten)]
    key: ApiKey,
}

/// API keys: made once, shown once, and kept as a hash.
///
/// ```
/// # tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
/// use ax1s_auth::{ApiKeys, Store};
///
/// let keys = ApiKeys::new(&Store::memory(), "acme");
/// let (key, text) = keys.make(42, "Reports", ["reports:read"], None).await?;
/// assert!(text.show().starts_with("acme_"));
///
/// let found = keys.check(text.show()).await?;
/// assert!(found.user == "42" && found.grants.allow("reports:read"));
/// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
/// ```
///
/// All begin with your prefix, so that they are found when someone puts one in public code by
/// mistake, and end with a checksum, so that a mistyped one does not reach the store.
#[derive(Clone)]
pub struct ApiKeys {
    store: Store,
    prefix: String,
}

fn name(id: &str) -> String {
    format!("key:{id}")
}

fn wrong() -> Error {
    Error::unauthorized("This API key is wrong, or over.").code("wrong_key")
}

impl ApiKeys {
    /// Keys that begin with `prefix_`.
    ///
    /// # Panics
    /// When the prefix is empty, is `ses`, or has something else than letters, digits and `_`.
    #[track_caller]
    pub fn new(store: &Store, prefix: &str) -> Self {
        let fine = prefix.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_');
        assert!(fine && !prefix.is_empty() && prefix != "ses", "{prefix:?} cannot begin API keys.");
        Self { store: store.clone(), prefix: prefix.into() }
    }

    #[cfg(feature = "http")]
    pub(crate) fn is(&self, text: &str) -> bool {
        text.strip_prefix(&self.prefix).is_some_and(|rest| rest.starts_with('_'))
    }

    /// Makes one. The text is only here: show it once.
    pub async fn make(
        &self,
        user: impl ToString,
        label: &str,
        may: impl Into<Grants>,
        time: Option<Duration>,
    ) -> Result<(ApiKey, Secret)> {
        let (ticket, text) = Ticket::new(&self.prefix);
        let ends = time.map(after);
        let key = ApiKey {
            id: ticket.id,
            user: user.to_string(),
            label: label.into(),
            grants: may.into(),
            created: now(),
            used: None,
            ends,
        };
        let kept = Kept { hash: ticket.hash, key };
        let owner = name(&kept.key.user);
        self.store.put(&name(&kept.key.id), &owner, ends.unwrap_or(FOREVER), &kept).await?;
        Ok((kept.key, text))
    }

    /// Whose key this is, and what it may do.
    pub async fn check(&self, text: &str) -> Result<ApiKey> {
        let ticket = Ticket::read(&self.prefix, text).ok_or_else(wrong)?;
        let found = self.store.get::<Kept>(&name(&ticket.id)).await?;
        let (mut kept, record) = found.ok_or_else(wrong)?;
        if !same(&kept.hash, &ticket.hash) {
            return Err(wrong());
        }
        if kept.key.used.is_none_or(|used| now() - used >= 60_000) {
            kept.key.used = Some(now());
            self.store.change(&record, &kept).await?;
        }
        kept.key.id = ticket.id;
        Ok(kept.key)
    }

    /// Those of a user, the newest first.
    pub async fn list(&self, user: impl ToString) -> Result<Vec<ApiKey>> {
        let found = self.store.list::<Kept>(&name(&user.to_string())).await?;
        let mut list: Vec<ApiKey> = found
            .into_iter()
            .map(|(kept, record)| ApiKey { id: record.name["key:".len()..].into(), ..kept.key })
            .collect();
        list.sort_by_key(|key| std::cmp::Reverse(key.created));
        Ok(list)
    }

    /// Removes one of this user's, and says whether there was one.
    pub async fn remove(&self, user: impl ToString, id: &str) -> Result<bool> {
        match self.store.get::<Kept>(&name(id)).await? {
            Some((kept, _)) if kept.key.user == user.to_string() => {
                self.store.remove(&name(id)).await
            }
            _ => Ok(false),
        }
    }
}
