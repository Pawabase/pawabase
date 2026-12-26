//! Codes from an authenticator app (TOTP, RFC 6238).

use deadpool_postgres::GenericClient;
use hmac::{Hmac, Mac};
use kernel::{Result, crypto::same};
use sha1::Sha1;

use crate::service::Svc;

/// A code changes every so many seconds.
const STEP: i64 = 30;

/// The letters of base32, the way authenticators take a secret.
const ALPHABET: &[u8; 32] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

/// Bytes in base32, without padding.
pub fn base32(bytes: &[u8]) -> String {
    let (mut out, mut held, mut bits) = (String::new(), 0u32, 0);
    for byte in bytes {
        held = held << 8 | u32::from(*byte);
        bits += 8;
        while bits >= 5 {
            bits -= 5;
            out.push(ALPHABET[(held >> bits & 31) as usize] as char);
        }
        held &= (1 << bits) - 1;
    }
    if bits > 0 {
        out.push(ALPHABET[(held << (5 - bits) & 31) as usize] as char);
    }
    out
}

/// The six digits an authenticator shows at a step.
pub fn totp(secret: &[u8], step: i64) -> String {
    let mut mac = Hmac::<Sha1>::new_from_slice(secret).expect("any length");
    mac.update(&step.to_be_bytes());
    let hash = mac.finalize().into_bytes();
    let at = (hash[19] & 15) as usize;
    format!(
        "{:06}",
        (u32::from_be_bytes([hash[at], hash[at + 1], hash[at + 2], hash[at + 3]]) & 0x7fff_ffff)
            % 1_000_000
    )
}

impl Svc {
    /// A code from an app. The step before and the one after count too, for clocks that are a
    /// little off.
    ///
    /// Its step is written down in the same statement that accepts it, so it works once.
    pub async fn check_totp(
        &self,
        client: &impl GenericClient,
        factor: &str,
        sealed: &[u8],
        code: &str,
    ) -> Result<bool> {
        let secret = self.app.seal.open("totp", sealed)?;
        let now = chrono::Utc::now().timestamp() / STEP;
        for step in [now, now - 1, now + 1] {
            if same(&totp(&secret, step), code) {
                return Ok(client
                    .execute(
                        "UPDATE auth.mfa_factors SET last_step = $2 \
                            WHERE id = $1 AND last_step < $2",
                        &[&factor, &step],
                    )
                    .await?
                    == 1);
            }
        }
        Ok(false)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn like_any_authenticator() {
        // RFC 6238, appendix B
        for (at, code) in [
            (59, "287082"),
            (1_111_111_109, "081804"),
            (1_234_567_890, "005924"),
            (20_000_000_000, "353130"),
        ] {
            assert_eq!(totp(b"12345678901234567890", at / STEP), code);
        }
        assert_eq!(
            base32(b"12345678901234567890"),
            "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        );
    }
}
