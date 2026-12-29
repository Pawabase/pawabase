//! Small things the project stores by name: settings, secrets, and sessions that were ended.

use ax1s_db::{Record, sql};
use serde_json::Value;

use super::{App, Changed};
use crate::engine::Error;

/// How much longer than a token lives its session is remembered as ended: clocks differ a little.
const MARGIN_SECONDS: i64 = 60;

impl App {
    /// A setting, or `None` when nobody ever changed it.
    pub async fn setting(&self, name: &str) -> crate::engine::Result<Option<Value>> {
        let row = self
            .db
            .maybe::<Record>(sql!("SELECT value FROM pb.settings WHERE name = {name}"))
            .await?;
        Ok(row.map(|row| row.get(0)))
    }

    /// Stores a setting. Whoever holds it in memory has to be told: see [`App::tell`].
    pub async fn set_setting(&self, name: &str, value: &Value) -> crate::engine::Result<()> {
        self.db
            .run(sql!(
                "INSERT INTO pb.settings (name, value) VALUES ({name}, {value})
                ON CONFLICT (name) DO UPDATE SET value = excluded.value, updated_at = now()"
            ))
            .await?;
        Ok(())
    }

    /// One of the project's secrets: what functions read as values.
    ///
    /// Studio writes `secret://NAME` where one stands for a password, for example in the settings
    /// of a mail server.
    pub async fn secret(&self, name: &str) -> crate::engine::Result<Option<String>> {
        let row =
            self.db.maybe::<Record>(sql!("SELECT sealed FROM fn.env WHERE name = {name}")).await?;
        let Some(row) = row else {
            return Ok(None);
        };
        let plain = self
            .seal
            .open(&format!("value {name}"), &row.get::<_, Vec<u8>>(0))
            .map_err(Error::internal)?;
        Ok(Some(String::from_utf8_lossy(&plain).into_owned()))
    }

    /// Ends sessions now: their tokens stop working everywhere, not only when they run out.
    ///
    /// A token is checked without asking the database, so the sessions that ended are held in
    /// memory with the keys. `token_seconds` is how long a token lives: after that it is refused
    /// for its age, and the session may be forgotten.
    pub async fn end_sessions(
        &self,
        sessions: &[String],
        token_seconds: i64,
    ) -> crate::engine::Result<()> {
        if sessions.is_empty() {
            return Ok(());
        }
        self.db
            .run(sql!("INSERT INTO pb.revoked (session, until)
                SELECT s, now() + make_interval(secs => {(token_seconds + MARGIN_SECONDS) as f64}) FROM unnest({sessions}::text[]) s
                ON CONFLICT (session) DO NOTHING"))
            .await?;
        self.changed(Changed::Keys).await
    }

    /// Takes back [`App::end_sessions`], for a machine that was stopped and may go on.
    pub async fn sessions_again(&self, sessions: &[String]) -> crate::engine::Result<()> {
        self.db.run(sql!("DELETE FROM pb.revoked WHERE session = ANY({sessions})")).await?;
        self.changed(Changed::Keys).await
    }
}
