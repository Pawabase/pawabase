//! Recovery codes, for when the authenticator is gone.

use deadpool_postgres::GenericClient;
use kernel::{Result, crypto::sha256};

/// How many someone gets.
const RECOVERY_CODES: usize = 10;

/// What is kept of a code. They have 64 random bits, so a plain hash is enough.
pub fn recovery_hash(user: &str, code: &str) -> String {
    sha256(&format!(
        "{user}:{}",
        code.replace('-', "").to_ascii_lowercase()
    ))
}

/// Makes a new set; the earlier ones stop working. This is the only time they are seen.
pub async fn fresh_codes(client: &impl GenericClient, user: &str) -> Result<Vec<String>> {
    let made: Vec<String> = (0..RECOVERY_CODES)
        .map(|_| {
            let raw = format!("{:016x}", rand::random::<u64>());
            format!(
                "{}-{}-{}-{}",
                &raw[..4],
                &raw[4..8],
                &raw[8..12],
                &raw[12..]
            )
        })
        .collect();
    let hashes: Vec<String> = made.iter().map(|c| recovery_hash(user, c)).collect();
    client
        .execute(
            "DELETE FROM auth.recovery_codes WHERE user_id = $1",
            &[&user],
        )
        .await?;
    client
        .execute(
            "INSERT INTO auth.recovery_codes (user_id, hash) \
                SELECT $1, h FROM unnest($2::text[]) h",
            &[&user, &hashes],
        )
        .await?;
    Ok(made)
}
