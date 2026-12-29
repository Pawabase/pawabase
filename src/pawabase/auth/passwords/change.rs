//! A new password: judged, compared with older ones, and hashed.

use ax1s_db::{Executor, sql};
use chrono::{TimeDelta, Utc};

use crate::auth::{
    config::Settings,
    service::{Svc, unprocessable},
    users::User,
};
use crate::engine::{Error, Result};

/// A password that is refused, with the field it was in.
fn refused(message: &str) -> Error {
    unprocessable(message)
        .code("weak_password")
        .details(serde_json::json!([{"field": "password", "message": message}]))
}

impl Svc {
    /// The hash of a new password, once every rule of the project lets it through. `user`: whose
    /// it will be, when they have an account already.
    pub async fn new_hash(
        &self,
        settings: &Settings,
        password: &str,
        email: &str,
        user: Option<&User>,
    ) -> Result<String> {
        let policy = &settings.password_policy;
        policy.check(password, email)?;
        if let Some(user) = user.filter(|_| policy.history > 0) {
            // the one they have is the newest of them
            let older: Vec<String> = self
                .app
                .db
                .values(sql!(
                    "SELECT hash FROM auth.old_passwords WHERE user_id = {user.id} \
                        ORDER BY id DESC LIMIT {policy.history as i64 - 1}"
                ))
                .await?;
            for hash in user.password.iter().chain(&older) {
                if self.passwords.check(password, Some(hash)).await? {
                    return Err(refused("Choose a password you have not used here before."));
                }
            }
        }
        if policy.check_leaks && self.leaks.has(password).await {
            return Err(refused(
                "This password was found in a data leak, so others may know it. Choose another.",
            ));
        }
        self.passwords.hash(password).await
    }
}

/// Keeps the password someone had, as many as the project wants to remember. Call it in the
/// transaction that gives them a new one, before that.
pub async fn keep_old(db: &dyn Executor, settings: &Settings, user: &str) -> Result<()> {
    let most = settings.password_policy.history as i64;
    if most > 0 {
        db.run(sql!(
            "INSERT INTO auth.old_passwords (user_id, hash) \
                SELECT id, password FROM auth.users WHERE id = {user} AND password IS NOT NULL"
        ))
        .await?;
    }
    db.run(sql!(
        "DELETE FROM auth.old_passwords WHERE user_id = {user} AND id NOT IN \
            (SELECT id FROM auth.old_passwords WHERE user_id = {user} ORDER BY id DESC LIMIT {most})"
    ))
    .await?;
    Ok(())
}

/// Whether someone's password is older than the project allows.
pub fn expired(settings: &Settings, user: &User) -> bool {
    let days = settings.password_policy.max_age_days;
    days > 0
        && user.password.is_some()
        && user.password_changed_at.unwrap_or(user.created_at) + TimeDelta::days(days) < Utc::now()
}
