//! The second steps someone has, and setting one up.

use deadpool_postgres::GenericClient;
use kernel::{Error, Result, events::Events};
use serde_json::{Value, json};

use super::{recovery::fresh_codes, totp::base32};
use crate::{
    codes::{self, wrong_code},
    config::Settings,
    mail::not_too_many,
    service::Svc,
    users::User,
};

/// Which kinds the project lets people set up.
pub fn offered(settings: &Settings) -> Vec<&'static str> {
    if settings.mfa.email {
        vec!["totp", "email"]
    } else {
        vec!["totp"]
    }
}

/// What someone can answer the second step with. Codes by email come after an app, and recovery
/// codes last.
pub async fn kinds(client: &impl GenericClient, user: &str) -> Result<Vec<String>> {
    Ok(client
        .query(
            "SELECT kind FROM (SELECT DISTINCT kind, kind = 'email' AS last FROM \
                auth.mfa_factors WHERE user_id = $1 AND confirmed_at IS NOT NULL ORDER BY 2) \
                k UNION ALL SELECT 'recovery_code' \
                WHERE EXISTS (SELECT 1 FROM auth.recovery_codes WHERE user_id = $1 AND \
                used_at IS NULL)",
            &[&user],
        )
        .await?
        .iter()
        .map(|row| row.get(0))
        .collect())
}

impl Svc {
    /// Starts setting one up; what to show comes back. It counts only after a first code from it:
    /// see [`Svc::confirm_factor`].
    pub async fn begin(
        &self,
        client: &impl GenericClient,
        settings: &Settings,
        user: &User,
        method: &str,
    ) -> Result<Value> {
        if !settings.mfa.enabled || !offered(settings).contains(&method) {
            return Err(Error::forbidden("This second step is turned off.").code("mfa_disabled"));
        }
        let email = user
            .email
            .as_deref()
            .filter(|_| !user.anonymous)
            .ok_or_else(|| {
                Error::conflict("A guest makes a full account first.").code("anonymous")
            })?;
        if method == "email" && user.email_verified_at.is_none() {
            return Err(
                Error::conflict("Confirm your email address first.").code("email_not_verified")
            );
        }
        client
            .execute(
                "DELETE FROM auth.mfa_factors WHERE user_id = $1 AND confirmed_at IS NULL",
                &[&user.id],
            )
            .await?;
        let id = kernel::id();
        if method == "email" {
            not_too_many(self, email)?;
            client
                .execute(
                    "INSERT INTO auth.mfa_factors (id, user_id, kind) VALUES ($1, $2, 'email')",
                    &[&id, &user.id],
                )
                .await?;
            self.queue_mail(client, "mfa_code", email, json!({"user_id": user.id}))
                .await?;
            return Ok(json!({"method": "email", "factor_id": id, "sent_to": email}));
        }
        let secret: [u8; 20] = rand::random();
        client
            .execute(
                "INSERT INTO auth.mfa_factors (id, user_id, kind, sealed) \
                    VALUES ($1, $2, 'totp', $3)",
                &[&id, &user.id, &self.app.seal.seal("totp", &secret)],
            )
            .await?;
        let mut uri = url::Url::parse("otpauth://totp").map_err(Error::internal)?;
        uri.set_path(&format!(
            "{}:{email}",
            settings.project_name.replace(':', " ")
        ));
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
    pub async fn confirm_factor(
        &self,
        client: &mut deadpool_postgres::Object,
        user: &User,
        code: &str,
    ) -> Result<Vec<String>> {
        let code = code.trim().replace(' ', "");
        let tx = client.transaction().await?;
        let row = tx
            .query_opt(
                "SELECT id, kind, sealed FROM auth.mfa_factors \
                    WHERE user_id = $1 AND confirmed_at IS NULL \
                    ORDER BY created_at DESC LIMIT 1 FOR UPDATE",
                &[&user.id],
            )
            .await?
            .ok_or_else(|| {
                Error::invalid("Start setting up a second step first.").code("not_enrolling")
            })?;
        let (id, kind): (String, String) = (row.get(0), row.get(1));
        let good = if kind == "totp" {
            self.check_totp(&tx, &id, row.get(2), &code).await?
        } else {
            self.take_digits(&tx, codes::MFA_EMAIL, &user.id, &code)
                .await?
                .is_some()
        };
        // a wrong try at the emailed code stays counted
        if !good {
            tx.commit().await?;
            return Err(wrong_code());
        }
        tx.execute(
            "DELETE FROM auth.mfa_factors WHERE user_id = $1 \
                AND id <> $2 AND (kind = $3 OR confirmed_at IS NULL)",
            &[&user.id, &id, &kind],
        )
        .await?;
        tx.execute(
            "UPDATE auth.mfa_factors SET confirmed_at = now() WHERE id = $1",
            &[&id],
        )
        .await?;
        let left: i64 = tx
            .query_one(
                "SELECT count(*) FROM auth.recovery_codes \
                    WHERE user_id = $1 AND used_at IS NULL",
                &[&user.id],
            )
            .await?
            .get(0);
        let fresh = if left == 0 {
            fresh_codes(&tx, &user.id).await?
        } else {
            vec![]
        };
        Events::emit(
            &tx,
            "auth.user.mfa_enabled",
            &json!({"user_id": user.id}),
            Some(&user.id),
            0,
        )
        .await?;
        tx.commit().await?;
        self.app.events.wake();
        Ok(fresh)
    }
}

/// Takes away every second step someone has, recovery codes included.
pub async fn remove(client: &impl GenericClient, user: &str) -> Result<()> {
    client
        .execute("DELETE FROM auth.mfa_factors WHERE user_id = $1", &[&user])
        .await?;
    client
        .execute(
            "DELETE FROM auth.recovery_codes WHERE user_id = $1",
            &[&user],
        )
        .await?;
    Ok(())
}
