//! Hashing passwords, on threads of its own: it is slow on purpose, and must not slow anything
//! else.

use std::sync::{
    Arc, Mutex,
    mpsc::{Receiver, SyncSender, sync_channel},
};

use argon2::{
    Algorithm, Argon2, Params, PasswordHash, PasswordHasher, PasswordVerifier, Version,
    password_hash::{SaltString, rand_core::OsRng},
};
use kernel::{Error, Result};
use tokio::sync::oneshot;

/// How many may wait for each thread before others are told to come back.
const WAITING: usize = 64;

/// The longest password that is hashed. What follows is cut off when one is checked, so nobody can
/// keep the threads busy with a huge one.
pub const LONGEST: usize = 1000;

/// Something for a thread to do.
type Work = Box<dyn FnOnce(&Argon2) + Send>;

/// The way to the threads. Half the processors work on passwords; the rest stay free for everything
/// else.
pub struct Passwords {
    queue: SyncSender<Work>,
    /// Checked when there is no account, so that takes as long.
    dummy: Arc<str>,
}

impl Passwords {
    /// Starts the threads, and makes the hash that is checked when there is no account.
    pub fn new() -> anyhow::Result<Self> {
        let threads = (std::thread::available_parallelism().map_or(1, |n| n.get()) / 2).max(1);
        let (queue, work) = sync_channel::<Work>(threads * WAITING);
        let work = Arc::new(Mutex::new(work));
        for _ in 0..threads {
            let work: Arc<Mutex<Receiver<Work>>> = work.clone();
            std::thread::Builder::new()
                .name("passwords".into())
                .spawn(move || {
                    let argon = argon();
                    loop {
                        let next = work.lock().unwrap_or_else(|e| e.into_inner()).recv();
                        match next {
                            Ok(run) => run(&argon),
                            Err(_) => return,
                        }
                    }
                })?;
        }
        let dummy = make(&argon(), &kernel::crypto::word(16))
            .map_err(|e| anyhow::anyhow!("hashing: {e}"))?;
        Ok(Self {
            queue,
            dummy: dummy.into(),
        })
    }

    /// Has a thread do something and waits for it. When too many wait already, it is refused at
    /// once with a 503.
    async fn run<T: Send + 'static>(
        &self,
        work: impl FnOnce(&Argon2) -> T + Send + 'static,
    ) -> Result<T> {
        let (say, hear) = oneshot::channel();
        // whoever gave up waiting is not worked for
        self.queue
            .try_send(Box::new(move |argon| {
                if !say.is_closed() {
                    let _ = say.send(work(argon));
                }
            }))
            .map_err(|_| Error {
                retry_after: Some(2),
                ..Error::unavailable(
                    "Too many people are signing in at once. Try again in a moment.",
                )
            })?;
        hear.await.map_err(Error::internal)
    }

    /// The hash to keep, with a salt of its own.
    pub async fn hash(&self, password: &str) -> Result<String> {
        let password = password.to_owned();
        self.run(move |argon| make(argon, &password))
            .await?
            .map_err(Error::internal)
    }

    /// Whether it is the right one. Takes the same time when there is nothing to compare it with.
    pub async fn check(&self, password: &str, stored: Option<&str>) -> Result<bool> {
        let (password, hash, real): (_, Arc<str>, _) = (
            password.chars().take(LONGEST).collect::<String>(),
            stored.map_or_else(|| self.dummy.clone(), Into::into),
            stored.is_some(),
        );
        let good = self
            .run(move |argon| {
                PasswordHash::new(&hash)
                    .is_ok_and(|h| argon.verify_password(password.as_bytes(), &h).is_ok())
            })
            .await?;
        Ok(good && real)
    }
}

/// OWASP: Argon2id, 19 MiB, two passes, one lane.
fn argon() -> Argon2<'static> {
    Argon2::new(
        Algorithm::Argon2id,
        Version::V0x13,
        Params::new(19_456, 2, 1, None).expect("good parameters"),
    )
}

/// One hash, in the usual text form.
fn make(
    argon: &Argon2,
    password: &str,
) -> std::result::Result<String, argon2::password_hash::Error> {
    Ok(argon
        .hash_password(password.as_bytes(), &SaltString::generate(&mut OsRng))?
        .to_string())
}
