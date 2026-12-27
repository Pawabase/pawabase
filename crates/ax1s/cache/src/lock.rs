//! A short lock in a store that several servers share, so that they do not all load the same.

use crate::store::{Item, Store};
use ax1s_core::{Id, Result};
use std::{sync::Arc, time::Duration};

/// A lock lets go by itself after this, should its owner be gone.
pub(crate) const LONGEST: Duration = Duration::from_secs(10);

/// Held while loading. It only saves work: if it is lost, something is loaded twice.
pub(crate) struct Lock {
    store: Arc<dyn Store>,
    key: String,
    token: Arc<str>,
}

impl Lock {
    /// Takes the lock, unless someone else has it.
    pub async fn take(store: &Arc<dyn Store>, key: &str) -> Result<Option<Self>> {
        let key = format!("{key}#lock");
        let token: Arc<str> = Id::new().to_string().into();
        // Made first: if we are dropped while asking, a lock we did get is let go too.
        let lock = Self { store: store.clone(), key, token };
        let item =
            Item { key: &lock.key, value: lock.token.clone(), keep: Some(LONGEST), tags: &[] };
        let ours = store.add(item).await?;
        if ours {
            return Ok(Some(lock));
        }
        lock.forget();
        Ok(None)
    }

    /// It was never ours, so there is nothing to let go of.
    fn forget(mut self) {
        self.key.clear();
    }
}

impl Drop for Lock {
    /// Lets go in the background, also when the load was dropped halfway.
    fn drop(&mut self) {
        if self.key.is_empty() {
            return;
        }
        if let Ok(runtime) = tokio::runtime::Handle::try_current() {
            let (store, token) = (self.store.clone(), self.token.clone());
            let key = std::mem::take(&mut self.key);
            runtime.spawn(async move {
                if let Err(error) = store.remove_if(&key, &token).await {
                    tracing::debug!(?error, "The lock around a load is left to expire.");
                }
            });
        }
    }
}
