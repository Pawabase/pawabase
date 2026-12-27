//! Passwords.

mod older;
mod rules;

pub use rules::Rules;

use crate::{
    Key,
    secret::{encode, random},
};
use argon2::{
    Algorithm, Argon2, Params, PasswordHash, PasswordHasher, PasswordVerifier, Version,
    password_hash::SaltString,
};
use ax1s_core::{Error, IntoSize, Result};
use std::sync::{
    Arc, OnceLock,
    atomic::{AtomicUsize, Ordering},
};
use tokio::sync::Semaphore;

/// Keeps passwords as Argon2id hashes, and checks them.
///
/// ```
/// # tokio::runtime::Builder::new_multi_thread().enable_all().build().unwrap().block_on(async {
/// use ax1s_auth::Passwords;
///
/// let passwords = Passwords::new();
/// let hash = passwords.hash("correct horse battery staple").await?; // keep this
///
/// passwords.check("correct horse battery staple", Some(&hash)).await?;
/// assert_eq!(passwords.check("wrong", Some(&hash)).await.unwrap_err().status(), 401);
/// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
/// ```
///
/// One hash takes 19 MB and some milliseconds on purpose. They are made on other threads, as many
/// at once as there are processors, and when far more are waiting, new ones get a 503.
#[derive(Clone)]
pub struct Passwords(Arc<Inner>);

struct Inner {
    argon: Argon2<'static>,
    pepper: Option<Key>,
    rules: Rules,
    room: Arc<Semaphore>,
    waiting: AtomicUsize,
    /// What is checked when there is no such user, so that it takes as long.
    nobody: OnceLock<String>,
}

/// A password that was right.
#[derive(Debug, Clone, PartialEq, Eq)]
#[must_use = "keep `renewed` when there is one"]
pub struct Right {
    /// The hash you have is of an older kind. Keep this one in its place.
    pub renewed: Option<String>,
}

const WAITING: usize = 1024;

fn wrong() -> Error {
    Error::unauthorized("The name or the password is wrong.").code("wrong_password")
}

impl Default for Passwords {
    fn default() -> Self {
        Self::new()
    }
}

impl Passwords {
    /// Argon2id as OWASP recommends it: 19 MB, two rounds.
    pub fn new() -> Self {
        Self::with(Params::new(19 * 1024, 2, 1, None).expect("these are fine"))
    }

    fn with(params: Params) -> Self {
        let cores = std::thread::available_parallelism().map_or(4, usize::from);
        Self(Arc::new(Inner {
            argon: Argon2::new(Algorithm::Argon2id, Version::V0x13, params),
            pepper: None,
            rules: Rules::new(),
            room: Arc::new(Semaphore::new(cores)),
            waiting: AtomicUsize::new(0),
            nobody: OnceLock::new(),
        }))
    }

    /// How much memory and how many rounds one takes. Hashes made with other numbers still work,
    /// and are renewed when their users come.
    ///
    /// # Panics
    /// When Argon2 does not take them: it needs at least 8 KB and one round.
    #[track_caller]
    pub fn cost(self, memory: impl IntoSize, rounds: u32) -> Self {
        let kilobytes = u32::try_from(memory.into_size() / 1024).unwrap_or(u32::MAX);
        let params = Params::new(kilobytes, rounds, 1, None);
        let params = params.unwrap_or_else(|error| panic!("Passwords::cost: {error}"));
        let new = Self::with(params);
        new.edit(|inner| {
            inner.pepper.clone_from(&self.0.pepper);
            inner.rules.clone_from(&self.0.rules);
        })
    }

    fn edit(mut self, change: impl FnOnce(&mut Inner)) -> Self {
        let inner = Arc::get_mut(&mut self.0);
        change(inner.expect("Passwords are set up before they are shared"));
        self
    }

    /// Mixes this key in, so that a stolen database alone is not enough to guess passwords. When
    /// the key is lost, all passwords are.
    pub fn pepper(self, key: &Key) -> Self {
        self.edit(|inner| inner.pepper = Some(key.clone()))
    }

    /// What a new password has to be like.
    pub fn rules(self, rules: Rules) -> Self {
        self.edit(|inner| inner.rules = rules)
    }

    /// Looks at a new password by the rules, and hashes it. `about` is what is known of the user,
    /// such as their name and e-mail, which should not be in it.
    pub async fn accept(&self, password: &str, about: &[&str]) -> Result<String> {
        self.0.rules.check(password, about)?;
        self.hash(password).await
    }

    /// Hashes it as it is.
    pub async fn hash(&self, password: &str) -> Result<String> {
        self.work(password, Inner::hash).await
    }

    /// Whether the password is right. Give `None` when there is no such user: it takes as long
    /// and says the same, so nobody learns who has an account.
    pub async fn check(&self, password: &str, hash: Option<&str>) -> Result<Right> {
        let hash = hash.filter(|hash| !hash.is_empty()).map(str::to_owned);
        self.work(password, move |inner, password| inner.check(password, hash)).await
    }

    /// The same for a user that may not be there. With the right password you get them back.
    ///
    /// ```
    /// # tokio::runtime::Builder::new_multi_thread().enable_all().build().unwrap().block_on(async {
    /// # use ax1s_auth::Passwords;
    /// # struct User { password: String }
    /// # let passwords = Passwords::new();
    /// # let found = Some(User { password: passwords.hash("secret").await? });
    /// // let found: Option<User> = db.maybe(…).await?;
    /// let (user, right) = passwords.of(found, |user| &user.password, "secret").await?;
    /// if let Some(hash) = right.renewed {
    ///     // update users set password = {hash} …
    /// }
    /// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
    /// ```
    pub async fn of<T>(
        &self,
        found: Option<T>,
        hash: impl Fn(&T) -> &str,
        password: &str,
    ) -> Result<(T, Right)> {
        let right = self.check(password, found.as_ref().map(hash)).await?;
        found.map(|user| (user, right)).ok_or_else(wrong)
    }

    async fn work<T: Send + 'static>(
        &self,
        password: &str,
        work: impl FnOnce(&Inner, &[u8]) -> Result<T> + Send + 'static,
    ) -> Result<T> {
        // So that nobody can keep us busy with megabytes.
        if password.len() > 1024 {
            return Err(Error::invalid("This password is too long."));
        }
        /// Counted, also when the request is given up.
        struct Waiting<'a>(&'a AtomicUsize);
        impl Drop for Waiting<'_> {
            fn drop(&mut self) {
                self.0.fetch_sub(1, Ordering::Relaxed);
            }
        }
        let waiting = Waiting(&self.0.waiting);
        if self.0.waiting.fetch_add(1, Ordering::Relaxed) >= WAITING {
            return Err(Error::unavailable("Too many are signing in. Try again in a moment."));
        }
        let room = self.0.room.clone().acquire_owned().await?;
        drop(waiting);
        let (inner, password) = (self.0.clone(), password.as_bytes().to_vec());
        tokio::task::spawn_blocking(move || {
            // It keeps its place until it is done, also when nobody waits for it.
            let _room = room;
            work(&inner, &password)
        })
        .await?
    }
}

fn argon(error: argon2::password_hash::Error) -> Error {
    Error::internal("Argon2 did not work.").because(error)
}

impl Inner {
    fn hash(&self, password: &[u8]) -> Result<String> {
        let salt = SaltString::encode_b64(&random::<16>()).map_err(argon)?;
        let make = |password: &[u8]| {
            Ok(self.argon.hash_password(password, &salt).map_err(argon)?.to_string())
        };
        match &self.pepper {
            None => make(password),
            Some(key) => {
                let mixed = encode(&key.mac("password", &[password]));
                Ok(format!("$pepper${}{}", key.id(), make(mixed.as_bytes())?))
            }
        }
    }

    fn check(&self, password: &[u8], hash: Option<String>) -> Result<Right> {
        let Some(hash) = hash else {
            if self.nobody.get().is_none() {
                let _ = self.nobody.set(self.hash(&random::<16>())?);
            }
            let _ = self.fits(password, self.nobody.get().map_or("", String::as_str));
            return Err(wrong());
        };
        match self.fits(password, &hash)? {
            None => Err(wrong()),
            Some(true) => Ok(Right { renewed: None }),
            Some(false) => Ok(Right { renewed: Some(self.hash(password)?) }),
        }
    }

    /// `None` when it is wrong, or whether the hash is as we would make it today.
    fn fits(&self, password: &[u8], hash: &str) -> Result<Option<bool>> {
        let (mixed, key, plain) = match hash.strip_prefix("$pepper$") {
            Some(rest) => {
                let (id, plain) = rest.split_at_checked(6).unwrap_or_default();
                let mac =
                    self.pepper.as_ref().and_then(|key| key.mac_by(id, "password", &[password]));
                let mac = mac.ok_or_else(|| {
                    Error::internal("This password was hashed with a key that is not here.")
                })?;
                (Some(encode(&mac)), Some(id), plain)
            }
            None => (None, None, hash),
        };
        let password = mixed.as_ref().map_or(password, |mixed| mixed.as_bytes());
        if !plain.starts_with("$argon2") {
            return Ok(older::fits(password, plain)?.then_some(false));
        }
        let parsed = PasswordHash::new(plain).map_err(argon)?;
        if self.argon.verify_password(password, &parsed).is_err() {
            return Ok(None);
        }
        let ours = self.argon.params();
        let same = Params::try_from(&parsed).is_ok_and(|theirs| {
            (theirs.m_cost(), theirs.t_cost(), theirs.p_cost())
                == (ours.m_cost(), ours.t_cost(), ours.p_cost())
        });
        let now = self.pepper.as_ref().map(Key::id);
        Ok(Some(same && parsed.algorithm.as_str() == "argon2id" && now.as_deref() == key))
    }
}
