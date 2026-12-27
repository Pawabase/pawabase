//! `get_or` for the typed cache.

use super::Memory;
use crate::flights::Turn;
use ax1s_core::Result;
use std::{borrow::Borrow, hash::Hash};

impl<K: Hash + Eq, V> Memory<K, V> {
    /// The value of this key, or else what `load` gives, which is then kept.
    ///
    /// However many ask at once, one of them loads and the others wait for it. An error is not
    /// kept: whoever waited gets a copy of it, and the next one to ask loads again. If the one
    /// that loads is dropped, another takes over. When the key is set or removed meanwhile, what
    /// was loaded is given to those who waited, but not kept.
    ///
    /// A loader must not ask for its own key: it would wait for itself.
    ///
    /// ```
    /// # #[tokio::main(flavor = "current_thread")] async fn main() -> ax1s_core::Result {
    /// use ax1s_cache::Memory;
    /// let cache: Memory<String, usize> = Memory::new(100);
    /// let length = cache.get_or("ada", async || Ok("Lovelace".len())).await?;
    /// assert_eq!(length, 8);
    /// # Ok(()) }
    /// ```
    pub async fn get_or<Q, F>(&self, key: &Q, load: F) -> Result<V>
    where
        K: Borrow<Q> + Clone,
        V: Clone,
        Q: Hash + Eq + ToOwned<Owned = K> + ?Sized,
        F: AsyncFnOnce() -> Result<V>,
    {
        if let Some(value) = self.get(key) {
            return Ok(value);
        }
        let owned = key.to_owned();
        loop {
            let lead = match self.flights.join(&owned, &[]) {
                Turn::Lead(lead) => lead,
                Turn::Wait(waiting) => match waiting.outcome().await {
                    Some(outcome) => return outcome,
                    None => continue,
                },
            };
            // Someone may have finished between our look and our turn.
            if let Some(value) = self.look(key, V::clone) {
                lead.finish(Ok(&value));
                return Ok(value);
            }
            let loaded = load().await;
            if let Ok(value) = &loaded {
                self.put(owned, value.clone(), self.ttl);
            }
            if !lead.finish(loaded.as_ref()) {
                self.remove(key);
            }
            return loaded;
        }
    }
}
