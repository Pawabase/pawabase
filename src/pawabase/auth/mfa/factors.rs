//! The second steps someone has, and setting one up.

use crate::engine::{Error, Result, events::Events};
use ax1s_db::{Db, Executor, Record, Sql, sql};
use serde_json::{Value, json};

use super::recovery::fresh_codes;
use crate::auth::{
    codes::{self, wrong_code},
    config::Settings,
    mail::not_too_many,
    service::Svc,
    users::User,
};
use ax1s_auth::base32;

/// Which kinds the project lets people set up.
pub fn offered(settings: &Settings) -> Vec<&'static str> {
    if settings.mfa.email { vec!["totp", "email"] } else { vec!["totp"] }
}

/// What someone can answer the second step with. Codes by email come after an app, and recovery
/// codes last.
pub async fn kinds(db: &dyn Executor, user: &str) -> Result<Vec<String>> {
    Ok(db
        .values(sql!(
            "SELECT kind FROM (SELECT DISTINCT kind, kind = 'email' AS last FROM \
                auth.mfa_factors WHERE user_id = {user} AND confirmed_at IS NOT NULL ORDER BY 2) \
                k UNION ALL SELECT 'recovery_code' \
                WHERE EXISTS (SELECT 1 FROM auth.recovery_codes WHERE user_id = {user} AND \
                used_at IS NULL)"
        ))
        .await?)
}

impl Svc {
    /// Starts setting one up; what to show comes back. It counts only after a first code from it:
    /// see [`Svc::confirm_factor`].
    pub async fn begin(
        &self,
        db: &dyn Executor,
        settings: &Settings,
        user: &User,
        method: &str,
    ) -> Result<Value> {
        if !settings.mfa.enabled || !offered(settings).contains(&method) {
            return Err(Error::forbidden("This second step is turned off.").code("mfa_disabled"));
        }
        let email = user.email.as_deref().filter(|_| !user.anonymous).ok_or_else(|| {
            Error::conflict("A guest makes a full account first.").code("anonymous")
        })?;
        if method == "email" && user.email_verified_at.is_none() {
            return Err(
                Error::conflict("Confirm your email address first.").code("email_not_verified")
            );
        }
        db.run(sql!(
            "DELETE FROM auth.mfa_factors WHERE user_id = {user.id} AND confirmed_at IS NULL"
        ))
        .await?;
        let id = crate::engine::id();
        if method == "email" {
            not_too_many(self, email)?;
            db.run(sql!(
                "INSERT INTO auth.mfa_factors (id, user_id, kind) VALUES ({id}, {user.id}, 'email')"
            ))
            .await?;
            self.queue_mail(db, "mfa_code", email, json!({"user_id": user.id})).await?;
            return Ok(json!({"method": "email", "factor_id": id, "sent_to": email}));
        }
        let secret: [u8; 20] = rand::random();
        db.run(Sql::numbered(
            "INSERT INTO auth.mfa_factors (id, user_id, kind, sealed) \
                    VALUES ($1, $2, 'totp', $3)",
            &[&id, &user.id, &self.app.seal.seal("totp", &secret)],
        ))
        .await?;
        let mut uri = url::Url::parse("otpauth://totp").map_err(Error::internal)?;
        uri.set_path(&format!("{}:{email}", settings.project_name.replace(':', " ")));
        uri.query_pairs_mut()
            .append_pair("secret", &base32(&secret))
            .append_pair("issuer", &settings.project_name);
        // authenticators read a plus as a plus
        Ok(json!({
            "method": "totp",
            "factor_id": id,
            "secret": base32(&secret),
            "otpauth_uri": uri.as_str().replace('+', "%20"),
        }))
    }

    /// Puts away the first code's proof that a new second step works. Gives back recovery codes
    /// when there were none.
    pub async fn confirm_factor(&self, db: &Db, user: &User, code: &str) -> Result<Vec<String>> {
        let code = code.trim().replace(' ', "");
        let tx = db.begin().await?;
        let row = tx
            .maybe::<Record>(sql!(
                "SELECT id, kind, sealed FROM auth.mfa_factors \
                    WHERE user_id = {user.id} AND confirmed_at IS NULL \
                    ORDER BY created_at DESC LIMIT 1 FOR UPDATE"
            ))
            .await?
            .ok_or_else(|| {
                Error::invalid("Start setting up a second step first.").code("not_enrolling")
            })?;
        let (id, kind): (String, String) = (row.get(0), row.get(1));
        let good = if kind == "totp" {
            self.check_totp(&tx, &id, &row.get::<_, Vec<u8>>(2), &code).await?
        } else {
            self.take_digits(&tx, codes::MFA_EMAIL, &user.id, &code).await?.is_some()
        };
        // a wrong try at the emailed code stays counted
        if !good {
            tx.commit().await?;
            return Err(wrong_code());
        }
        tx.run(sql!(
            "DELETE FROM auth.mfa_factors WHERE user_id = {user.id} \
                AND id <> {id} AND (kind = {kind} OR confirmed_at IS NULL)"
        ))
        .await?;
        tx.run(sql!("UPDATE auth.mfa_factors SET confirmed_at = now() WHERE id = {id}")).await?;
        let left: i64 = tx
            .value(sql!(
                "SELECT count(*) FROM auth.recovery_codes \
                    WHERE user_id = {user.id} AND used_at IS NULL"
            ))
            .await?;
        let fresh = if left == 0 { fresh_codes(&tx, &user.id).await? } else { vec![] };
        Events::emit(&tx, "auth.user.mfa_enabled", &json!({"user_id": user.id}), Some(&user.id), 0)
            .await?;
        tx.commit().await?;
        self.app.events.wake();
        Ok(fresh)
    }
}

/// Takes away every second step someone has, recovery codes included.
pub async fn remove(db: &dyn Executor, user: &str) -> Result<()> {
    db.run(sql!("DELETE FROM auth.mfa_factors WHERE user_id = {user}")).await?;
    db.run(sql!("DELETE FROM auth.recovery_codes WHERE user_id = {user}")).await?;
    Ok(())
}
