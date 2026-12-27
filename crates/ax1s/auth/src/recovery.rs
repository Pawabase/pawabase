//! Codes on paper, for when the phone is gone.

use crate::{
    Key, Store, Throttle,
    secret::{Secret, encode, letters, same},
    store::FOREVER,
};
use ax1s_core::{Error, Result};

/// Ten codes to print or keep in a safe place. Each works once.
///
/// ```
/// # tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap().block_on(async {
/// use ax1s_auth::{Key, Recovery, Store};
///
/// let recovery = Recovery::new(&Store::memory(), &Key::random());
/// let codes = recovery.make(42).await?; // show them once
/// recovery.check(42, codes[3].show()).await?;
/// assert_eq!(recovery.left(42).await?, 9);
/// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
/// ```
#[derive(Clone)]
pub struct Recovery {
    store: Store,
    key: Key,
    guesses: Throttle,
}

fn name(user: &str) -> String {
    format!("recovery:{user}")
}

impl Recovery {
    /// Kept in this store, as hashes made with this key.
    pub fn new(store: &Store, key: &Key) -> Self {
        let guesses = Throttle::new(store, "recovery", 10, "1h");
        Self { store: store.clone(), key: key.clone(), guesses }
    }

    /// Makes ten new ones. Those from before are over.
    pub async fn make(&self, user: impl ToString) -> Result<Vec<Secret>> {
        let user = user.to_string();
        let codes: Vec<String> = (0..10).map(|_| letters(12)).collect();
        let hashes: Vec<String> =
            codes.iter().map(|code| encode(&self.hash(&user, code))).collect();
        self.store.put(&name(&user), "", FOREVER, &hashes).await?;
        let written = codes.iter().map(|code| [&code[..4], &code[4..8], &code[8..]].join("-"));
        Ok(written.map(Secret::new).collect())
    }

    fn hash(&self, user: &str, code: &str) -> [u8; 32] {
        self.key.mac("recovery", &[user.as_bytes(), code.as_bytes()])
    }

    /// Whether it is one of them. It does not work again.
    pub async fn check(&self, user: impl ToString, code: &str) -> Result {
        let user = user.to_string();
        self.guesses.hit(&user).await?;
        let code: String = code.chars().filter(char::is_ascii_alphanumeric).collect();
        let code = code.to_lowercase();
        let parts: [&[u8]; 2] = [user.as_bytes(), code.as_bytes()];
        let wanted: Vec<String> =
            self.key.macs("recovery", &parts).map(|mac| encode(&mac)).collect();
        while let Some((mut hashes, record)) = self.store.get::<Vec<String>>(&name(&user)).await? {
            let before = hashes.len();
            hashes.retain(|hash| !wanted.iter().any(|wanted| same(hash, wanted)));
            if hashes.len() == before {
                break;
            }
            if self.store.change(&record, &hashes).await? {
                return self.guesses.reset(&user).await;
            }
        }
        Err(Error::unauthorized("This is not one of your recovery codes.").code("wrong_code"))
    }

    /// How many are left.
    pub async fn left(&self, user: impl ToString) -> Result<usize> {
        let found = self.store.get::<Vec<String>>(&name(&user.to_string())).await?;
        Ok(found.map_or(0, |(hashes, _)| hashes.len()))
    }

    /// Removes them.
    pub async fn remove(&self, user: impl ToString) -> Result {
        self.store.remove(&name(&user.to_string())).await.map(drop)
    }
}
