//! Recovery codes, for when the authenticator is gone.

use crate::engine::{Result, crypto::sha256};
use ax1s_db::{Executor, sql};

/// How many someone gets.
const RECOVERY_CODES: usize = 10;

/// What is kept of a code. They have 64 random bits, so a plain hash is enough.
pub fn recovery_hash(user: &str, code: &str) -> String {
    sha256(&format!("{user}:{}", code.replace('-', "").to_ascii_lowercase()))
}

/// Makes a new set; the earlier ones stop working. This is the only time they are seen.
pub async fn fresh_codes(db: &dyn Executor, user: &str) -> Result<Vec<String>> {
    let made: Vec<String> = (0..RECOVERY_CODES)
        .map(|_| {
            let raw = format!("{:016x}", rand::random::<u64>());
            format!("{}-{}-{}-{}", &raw[..4], &raw[4..8], &raw[8..12], &raw[12..])
        })
        .collect();
    let hashes: Vec<String> = made.iter().map(|c| recovery_hash(user, c)).collect();
    db.run(sql!("DELETE FROM auth.recovery_codes WHERE user_id = {user}")).await?;
    db.run(sql!(
        "INSERT INTO auth.recovery_codes (user_id, hash) \
                SELECT {user}, h FROM unnest({hashes}::text[]) h"
    ))
    .await?;
    Ok(made)
}
