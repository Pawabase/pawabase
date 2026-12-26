//! Hashing passwords, on threads of its own: it is slow on purpose, and must not slow anything else.

use std::sync::{Arc, Mutex, mpsc::{Receiver, SyncSender, sync_channel}};
use argon2::{Algorithm, Argon2, Params, PasswordHash, PasswordHasher, PasswordVerifier, Version, password_hash::{SaltString, rand_core::OsRng}};
use kernel::{Error, Result};
use tokio::sync::oneshot;
use crate::{config::PasswordPolicy, service::unprocessable};

/// How many may wait for each thread before others are told to come back.
const WAITING: usize = 64;
pub const LONGEST: usize = 1000;
/// What guessers try first; digits and marks at the end do not make one of these another.
const COMMON: [&str; 64] = ["password", "passw0rd", "p@ssword", "p@ssw0rd", "123456", "1234567", "12345678", "123456789", "1234567890", "111111", "000000", "123123", "654321", "qwerty", "qwertyuiop", "qwerty123", "1q2w3e4r", "1qaz2wsx", "asdfgh", "asdfghjkl", "zxcvbn", "zxcvbnm", "abc", "abcd", "abcdef", "abcdefg", "letmein", "welcome",
    "admin", "administrator", "root", "login", "user", "guest", "test", "testing", "changeme", "secret", "master", "iloveyou", "sunshine", "princess", "monkey", "dragon", "football", "baseball", "superman", "batman", "shadow", "michael", "jordan", "trustno", "whatever", "freedom", "starwars", "computer", "internet", "samsung", "google", "hello", "helloworld", "jesus", "pokemon", "access"];
type Work = Box<dyn FnOnce(&Argon2) + Send>;

pub struct Passwords { queue: SyncSender<Work>, /// Checked when there is no account, so that takes as long.
    dummy: Arc<str> }
/// OWASP: Argon2id, 19 MiB, two passes, one lane.
fn argon() -> Argon2<'static> { Argon2::new(Algorithm::Argon2id, Version::V0x13, Params::new(19_456, 2, 1, None).expect("good parameters")) }
fn make(argon: &Argon2, password: &str) -> std::result::Result<String, argon2::password_hash::Error> { Ok(argon.hash_password(password.as_bytes(), &SaltString::generate(&mut OsRng))?.to_string()) }

impl Passwords {
    pub fn new() -> anyhow::Result<Self> {
        let threads = (std::thread::available_parallelism().map_or(1, |n| n.get()) / 2).max(1);
        let (queue, work) = sync_channel::<Work>(threads * WAITING);
        let work = Arc::new(Mutex::new(work));
        for _ in 0..threads {
            let work: Arc<Mutex<Receiver<Work>>> = work.clone();
            std::thread::Builder::new().name("passwords".into()).spawn(move || {
                let argon = argon();
                loop {
                    let next = work.lock().unwrap_or_else(|e| e.into_inner()).recv();
                    match next { Ok(run) => run(&argon), Err(_) => return }
                }
            })?;
        }
        let dummy = make(&argon(), &kernel::crypto::word(16)).map_err(|e| anyhow::anyhow!("hashing: {e}"))?;
        Ok(Self { queue, dummy: dummy.into() })
    }
    async fn run<T: Send + 'static>(&self, work: impl FnOnce(&Argon2) -> T + Send + 'static) -> Result<T> {
        let (say, hear) = oneshot::channel();
        // whoever gave up waiting is not worked for
        self.queue.try_send(Box::new(move |argon| if !say.is_closed() { let _ = say.send(work(argon)); }))
            .map_err(|_| Error { retry_after: Some(2), ..Error::unavailable("Too many people are signing in at once. Try again in a moment.") })?;
        hear.await.map_err(Error::internal)
    }
    pub async fn hash(&self, password: &str) -> Result<String> {
        let password = password.to_owned();
        self.run(move |argon| make(argon, &password)).await?.map_err(Error::internal)
    }
    /// Whether it is the right one. Takes the same time when there is nothing to compare it with.
    pub async fn check(&self, password: &str, stored: Option<&str>) -> Result<bool> {
        let (password, hash, real): (_, Arc<str>, _) = (password.chars().take(LONGEST).collect::<String>(), stored.map_or_else(|| self.dummy.clone(), Into::into), stored.is_some());
        let good = self.run(move |argon| PasswordHash::new(&hash).is_ok_and(|h| argon.verify_password(password.as_bytes(), &h).is_ok())).await?;
        Ok(good && real)
    }
}

impl PasswordPolicy {
    pub fn check(&self, password: &str, email: &str) -> Result<()> {
        let mut problems = Vec::new();
        if password.chars().count() < self.min_length { problems.push(format!("at least {} characters", self.min_length)); }
        if password.chars().count() > self.max_length.min(LONGEST) { problems.push(format!("at most {} characters", self.max_length.min(LONGEST))); }
        if self.min_unique > 0 && password.chars().collect::<std::collections::HashSet<_>>().len() < self.min_unique { problems.push(format!("at least {} different characters", self.min_unique)); }
        let low = password.to_lowercase();
        if self.no_common && COMMON.contains(&low.trim_end_matches(|c: char| c.is_ascii_digit() || "!.?@#$".contains(c))) || self.no_common && COMMON.contains(&low.as_str()) { problems.push("something other people do not use too".into()); }
        if self.no_personal && email.split('@').next().unwrap_or_default().split(['.', '_', '-', '+']).any(|p| p.chars().count() >= 3 && low.contains(&p.to_lowercase())) { problems.push("nothing from your name or email address".into()); }
        for (wanted, found, what) in [(self.upper, password.chars().any(char::is_uppercase), "an uppercase letter"), (self.lower, password.chars().any(char::is_lowercase), "a lowercase letter"),
            (self.digit, password.chars().any(|c| c.is_ascii_digit()), "a number"), (self.symbol, password.chars().any(|c| !c.is_alphanumeric()), "a symbol")] {
            if wanted && !found { problems.push(what.into()); }
        }
        if !email.is_empty() && password.eq_ignore_ascii_case(email) { problems.push("something other than your email address".into()); }
        if problems.is_empty() { return Ok(()); }
        let message = format!("The password needs {}.", problems.join(", "));
        Err(unprocessable(message.clone()).code("weak_password").details(serde_json::json!([{"field": "password", "message": message}])))
    }
}
