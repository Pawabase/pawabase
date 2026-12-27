//! Hashing passwords. It is slow on purpose, so it happens on threads of its own, and when too many
//! wait for one, others are told to come back.

use crate::engine::{Error, Result};

/// The longest password that is taken, in bytes.
pub const LONGEST: usize = 1000;

/// Argon2id, as OWASP recommends it.
#[derive(Default)]
pub struct Passwords(ax1s_auth::Passwords);

/// Too many are being hashed.
fn busy(error: ax1s_core::Error) -> Error {
    if error.status() != 503 {
        return Error::internal(error);
    }
    Error {
        retry_after: Some(2),
        ..Error::unavailable("Too many people are signing in at once. Try again in a moment.")
    }
}

impl Passwords {
    /// The hash to keep, with a salt of its own.
    pub async fn hash(&self, password: &str) -> Result<String> {
        self.0.hash(password).await.map_err(busy)
    }

    /// Whether it is the right one. Takes the same time when there is nothing to compare it with.
    pub async fn check(&self, password: &str, stored: Option<&str>) -> Result<bool> {
        match self.0.check(password, stored).await {
            Ok(_) => Ok(true),
            // wrong, or longer than any that is kept
            Err(error) if matches!(error.status(), 400..=422) => Ok(false),
            Err(error) => Err(busy(error)),
        }
    }
}
