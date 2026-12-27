//! Codes from an authenticator app (TOTP, RFC 6238).

use crate::engine::{Result, crypto::same};
use ax1s_auth::totp_code;
use ax1s_db::{Executor, sql};

use crate::auth::service::Svc;

/// A code changes every so many seconds.
const STEP: i64 = 30;

impl Svc {
    /// A code from an app. The step before and the one after count too, for clocks that are a
    /// little off.
    ///
    /// Its step is written down in the same statement that accepts it, so it works once.
    pub async fn check_totp(
        &self,
        db: &dyn Executor,
        factor: &str,
        sealed: &[u8],
        code: &str,
    ) -> Result<bool> {
        let secret = self.app.seal.open("totp", sealed)?;
        let now = chrono::Utc::now().timestamp() / STEP;
        for step in [now, now - 1, now + 1] {
            if same(&totp_code(&secret, (step * STEP) as u64), code) {
                return Ok(db
                    .run(sql!(
                        "UPDATE auth.mfa_factors SET last_step = {step} \
                            WHERE id = {factor} AND last_step < {step}"
                    ))
                    .await?
                    == 1);
            }
        }
        Ok(false)
    }
}
