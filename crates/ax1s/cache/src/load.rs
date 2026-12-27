//! `get_or`: give what is there, or load it once, whatever happens to the store.

use crate::{
    cache::Cache,
    flights::{Lead, Turn},
    lock::{LONGEST, Lock},
    text::Found,
};
use ax1s_core::{Error, Result};
use serde::{Serialize, de::DeserializeOwned};
use std::{sync::Arc, time::Duration};
use tokio::time::{Instant, sleep, timeout};

/// How long a load waits for the store before it goes on without.
const PATIENCE: Duration = Duration::from_secs(2);

/// Whose turn it is among servers.
enum Claim {
    /// Ours, with the lock, or without one if the store does not work.
    Ours(Option<Lock>),
    /// Another server has loaded it.
    Loaded(Found),
    /// Another server is loading it.
    Theirs,
}

impl Cache {
    /// The value of this key, or else what `load` gives, which is then kept.
    ///
    /// However many ask at once, one of them loads and the others wait for it; several servers
    /// with the same store also wait for each other, for up to ten seconds. An error is not kept:
    /// whoever waited in this process gets a copy of it, and the next one to ask loads again. If
    /// the one that loads is dropped, another takes over.
    ///
    /// A store that fails does not matter here: the value is loaded, and a warning is logged.
    ///
    /// A loader must not ask for its own key: it would wait for itself.
    pub async fn get_or<T, F>(&self, key: impl AsRef<str>, load: F) -> Result<T>
    where
        T: Serialize + DeserializeOwned,
        F: AsyncFnOnce() -> Result<T>,
    {
        let key = self.key(key.as_ref())?;
        let landed = self.shared.flights.landed();
        let mut old = None;
        if let Some(found) = self.look_or_go_on(&key).await {
            // A value of another type, perhaps from an older version of the app, is loaded again.
            match found.read(&key) {
                Ok(value) if found.fresh() => {
                    self.count(1, 0);
                    return Ok(value);
                }
                Ok(value) => old = Some(value),
                Err(error) => tracing::debug!(?error, "Loading it again."),
            }
        }
        self.count(0, 1);
        loop {
            match self.shared.flights.join(&key, &self.tags) {
                Turn::Lead(lead) => return self.lead(key, lead, landed, old, load).await,
                Turn::Wait(waiting) => {
                    if let Some(old) = old {
                        return Ok(old);
                    }
                    match waiting.outcome().await {
                        Some(Ok(text)) => match Found::new(text).read(&key) {
                            Ok(value) => return Ok(value),
                            Err(_) => return load().await,
                        },
                        Some(Err(error)) => return Err(error),
                        None => {}
                    }
                }
            }
        }
    }

    async fn lead<T, F>(
        &self,
        key: String,
        lead: Lead<'_, String, Arc<str>>,
        landed: u64,
        old: Option<T>,
        load: F,
    ) -> Result<T>
    where
        T: Serialize + DeserializeOwned,
        F: AsyncFnOnce() -> Result<T>,
    {
        // Another load ended since we looked: perhaps it was this one.
        if self.shared.flights.landed() != landed
            && let Some(found) = self.look_or_go_on(&key).await.filter(Found::fresh)
            && let Ok(value) = found.read(&key)
        {
            lead.finish(Ok(&found.text));
            return Ok(value);
        }

        let lock = match self.claim(&key, old.is_some()).await {
            Claim::Ours(lock) => lock,
            Claim::Theirs => {
                if let Some(old) = old {
                    return Ok(old);
                }
                None
            }
            Claim::Loaded(found) => {
                if let Ok(value) = found.read(&key) {
                    lead.finish(Ok(&found.text));
                    return Ok(value);
                }
                None
            }
        };

        self.shared.loads.add(1);
        let value = match (load().await, old) {
            (Ok(value), _) => value,
            (Err(error), Some(old)) => {
                tracing::warn!(?error, key, "Loading failed. Using the old value.");
                return Ok(old);
            }
            (Err(error), None) => {
                lead.finish(Err(&error));
                return Err(error);
            }
        };
        match self.pack(&value, self.ttl) {
            Ok(packed) => {
                let store_works = !self.shared.down();
                if store_works {
                    self.or_go_on(self.keep(&key, &packed)).await;
                } else {
                    self.keep_near(&key, &packed.text, packed.keep);
                }
                // Set or removed while we were loading: what we kept may be too old.
                if !lead.finish(Ok(&packed.text)) && store_works {
                    self.or_go_on(self.remove_full(&[&key])).await;
                }
            }
            Err(error) => tracing::warn!(?error, key, "This value cannot be kept."),
        }
        drop(lock);
        Ok(value)
    }

    /// Agrees with other servers on who loads. Whoever has an old value does not wait.
    async fn claim(&self, key: &str, hurry: bool) -> Claim {
        if !self.store.shared() {
            return Claim::Ours(None);
        }
        let start = Instant::now();
        let mut pause = Duration::from_millis(15);
        loop {
            if self.shared.down() {
                return Claim::Ours(None);
            }
            match self.or_go_on(Lock::take(&self.store, key)).await {
                None => return Claim::Ours(None),
                Some(Some(lock)) => {
                    // Its last owner may have loaded it just after we looked.
                    return match self.look_or_go_on(key).await.filter(Found::fresh) {
                        Some(found) => Claim::Loaded(found),
                        None => Claim::Ours(Some(lock)),
                    };
                }
                Some(None) if hurry => return Claim::Theirs,
                Some(None) if start.elapsed() > LONGEST => return Claim::Ours(None),
                Some(None) => {}
            }
            sleep(pause.mul_f64(0.75 + fastrand::f64() * 0.5)).await;
            pause = (pause * 3 / 2).min(Duration::from_millis(250));
            if let Some(found) = self.look_or_go_on(key).await.filter(Found::fresh) {
                return Claim::Loaded(found);
            }
        }
    }

    async fn look_or_go_on(&self, key: &str) -> Option<Found> {
        if self.shared.down() {
            return self.look_near(key);
        }
        self.or_go_on(self.look(key)).await.flatten()
    }

    /// Waits for the store, but not for long. When it fails, that is counted and logged.
    async fn or_go_on<R>(&self, work: impl Future<Output = Result<R>>) -> Option<R> {
        let done = if self.store.shared() {
            let late = || Error::timeout("The cache did not answer in time.");
            timeout(PATIENCE, work).await.unwrap_or_else(|_| Err(late()))
        } else {
            work.await
        };
        done.inspect_err(|error| self.shared.failed(error)).ok()
    }
}
