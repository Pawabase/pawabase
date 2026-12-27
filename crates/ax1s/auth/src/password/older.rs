//! Hashes that another system made. They work, and are renewed when their users come.

use ax1s_core::{Error, Result};
use base64::{Engine, engine::general_purpose::STANDARD};
use ring::pbkdf2;
use std::num::NonZeroU32;

pub(super) fn fits(password: &[u8], hash: &str) -> Result<bool> {
    // Django and Werkzeug: `pbkdf2_sha256$600000$salt$hash`.
    if let Some(rest) = hash.strip_prefix("pbkdf2_sha256$") {
        let mut parts = rest.split('$');
        let mut read = || {
            let rounds: NonZeroU32 = parts.next()?.parse().ok()?;
            let salt = parts.next()?;
            Some((rounds, salt, STANDARD.decode(parts.next()?).ok()?))
        };
        let (rounds, salt, wanted) = read().ok_or_else(unknown)?;
        let algorithm = pbkdf2::PBKDF2_HMAC_SHA256;
        return Ok(pbkdf2::verify(algorithm, rounds, salt.as_bytes(), password, &wanted).is_ok());
    }
    if hash.starts_with("$2") {
        #[cfg(feature = "bcrypt")]
        return bcrypt::verify(password, hash)
            .map_err(|error| Error::internal("A bcrypt hash cannot be read.").because(error));
        #[cfg(not(feature = "bcrypt"))]
        return Err(Error::internal(
            "This is a bcrypt hash. Turn on the feature `bcrypt` of ax1s-auth to read it.",
        ));
    }
    Err(unknown())
}

fn unknown() -> Error {
    Error::internal("A password in the database is hashed in a way that ax1s-auth cannot read.")
}
