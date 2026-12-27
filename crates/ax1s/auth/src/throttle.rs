//! Limits against guessing.

use crate::store::{Store, now};
use ax1s_core::{Error, IntoDuration, Result};
use std::time::Duration;

/// Lets something happen only so often. It counts in the store, so all servers count together.
///
/// ```
/// # tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
/// use ax1s_auth::{Store, Throttle};
///
/// let guesses = Throttle::new(&Store::memory(), "guesses", 5, "15m");
/// for _ in 0..5 {
///     guesses.hit("ada@example.com").await?;
/// }
/// assert_eq!(guesses.hit("ada@example.com").await.unwrap_err().status(), 429);
///
/// guesses.reset("ada@example.com").await?; // she got it right
/// guesses.hit("ada@example.com").await?;
/// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
/// ```
#[derive(Clone)]
pub struct Throttle {
    store: Store,
    name: String,
    most: u32,
    window: Duration,
}

impl Throttle {
    /// At most this many in this time.
    #[track_caller]
    pub fn new(store: &Store, name: &str, most: u32, window: impl IntoDuration) -> Self {
        Self { store: store.clone(), name: name.into(), most, window: window.into_duration() }
    }

    fn key(&self, who: &str) -> String {
        // Hashed, since it can be of any length and is nobody's business.
        let who = who.trim().to_lowercase();
        format!("hits:{}:{}", self.name, crate::secret::encode(&crate::secret::sha256(who)))
    }

    /// Counts one more, *before* you try it, so that many at once do not slip through. The error
    /// is a 429 that says in `details` after how many seconds it goes on.
    pub async fn hit(&self, who: &str) -> Result {
        let (count, ends) = self.store.hit(&self.key(who), self.window).await?;
        if count <= i64::from(self.most) {
            return Ok(());
        }
        let wait = (ends - now()).max(0) / 1000 + 1;
        Err(Error::too_many("Too many tries. Wait a little.")
            .code("too_many_tries")
            .details([("retry_after", wait)].into_iter().collect::<serde_json::Value>()))
    }

    /// Starts counting anew.
    pub async fn reset(&self, who: &str) -> Result {
        self.store.remove(&self.key(who)).await.map(drop)
    }
}
