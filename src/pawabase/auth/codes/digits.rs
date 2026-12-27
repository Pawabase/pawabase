//! Six digits, for people who type them in.
//!
//! There are only a million, so three things protect them: few tries, a short life, and a hash that
//! needs the server's secret.

use crate::engine::Result;
use ax1s_db::{Executor, Record, sql};
use serde_json::Value;

use super::tokens::{Code, TRIES, put};
use crate::auth::service::Svc;

impl Svc {
    /// Six digits can all be tried, so their hash needs something only this server knows.
    fn digits_hash(&self, purpose: &str, about: &str, code: &str) -> String {
        self.derive("code", &format!("{purpose}\0{about}\0{code}"))
    }

    /// Makes six digits about an address or an account; earlier ones stop working.
    pub async fn new_digits(
        &self,
        db: &dyn Executor,
        purpose: &str,
        about: &str,
        data: &Value,
    ) -> Result<String> {
        let code = format!("{:06}", rand::random_range(0..1_000_000));
        db.run(sql!(
            "UPDATE auth.codes SET used_at = now() \
                    WHERE email = {about} AND purpose = {purpose} \
                    AND used_at IS NULL"
        ))
        .await?;
        put(db, purpose, Some(&self.digits_hash(purpose, about, &code)), None, Some(about), data)
            .await?;
        Ok(code)
    }

    /// Tries six digits: the same statement counts the try and, when they are right, uses them up.
    pub async fn take_digits(
        &self,
        db: &dyn Executor,
        purpose: &str,
        about: &str,
        code: &str,
    ) -> Result<Option<Code>> {
        let hash = self.digits_hash(purpose, about, code.trim());
        Ok(db
            .all::<Record>(sql!(
                "UPDATE auth.codes SET attempts = attempts + 1, \
                    used_at = CASE WHEN hash = {hash} THEN now() END \
                    WHERE email = {about} AND purpose = {purpose} \
                    AND used_at IS NULL AND expires_at > now() \
                    AND attempts < {TRIES} RETURNING user_id, email, data, used_at IS NOT NULL"
            ))
            .await?
            .iter()
            .find(|row| row.get(3))
            .map(Code::read))
    }
}
