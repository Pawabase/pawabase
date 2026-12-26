//! The first admin of a project, whom nobody could have made.

use anyhow::ensure;
use deadpool_postgres::GenericClient;
use kernel::{
    Result,
    crypto::{sha256, word},
};

use crate::{config::PasswordPolicy, service::Svc, users};

/// What the code from the log is for.
pub const FIRST: &str = "first_admin";

/// What an admin's password must have. The project's settings do not change it.
pub const POLICY: PasswordPolicy = PasswordPolicy {
    min_length: 10,
    max_length: 1000,
    upper: false,
    lower: false,
    digit: false,
    symbol: false,
    min_unique: 0,
    no_common: true,
    no_personal: false,
};

/// A project without admins gets its first from the settings, or a code in the log that makes one.
pub async fn first(svc: &Svc) -> anyhow::Result<()> {
    let client = svc.app.db().await.map_err(|e| anyhow::anyhow!(e.message))?;
    if any(&client).await.map_err(|e| anyhow::anyhow!(e.message))? {
        return Ok(());
    }
    if let (Some(email), Some(password)) = (
        &svc.app.settings.admin_email,
        &svc.app.settings.admin_password,
    ) {
        let email = users::email(email)
            .map_err(|_| anyhow::anyhow!("ADMIN_EMAIL is not an email address"))?;
        ensure!(
            POLICY.check(password, &email).is_ok(),
            "ADMIN_PASSWORD needs at least {} characters, and not to be the address",
            POLICY.min_length
        );
        let hash = svc
            .passwords
            .hash(password)
            .await
            .map_err(|e| anyhow::anyhow!(e.message))?;
        if insert_first(&client, &email, &hash)
            .await
            .map_err(|e| anyhow::anyhow!(e.message))?
            .is_some()
        {
            tracing::info!("made the first Studio admin from ADMIN_EMAIL");
        }
        return Ok(());
    }
    let code = word(18);
    client
        .execute("DELETE FROM auth.codes WHERE purpose = $1", &[&FIRST])
        .await?;
    client
        .execute(
            "INSERT INTO auth.codes (id, purpose, hash, expires_at) \
                VALUES ($1, $2, $3, now() + interval '7 days')",
            &[&kernel::id(), &FIRST, &sha256(&code)],
        )
        .await?;
    tracing::warn!(
        code,
        "nobody can use Studio yet: open it and make the first admin with this code. \
            It works once, for a week or until the next start"
    );
    Ok(())
}

/// Whether there is an admin.
pub async fn any(client: &impl GenericClient) -> Result<bool> {
    Ok(client
        .query_one("SELECT EXISTS (SELECT 1 FROM auth.admins)", &[])
        .await?
        .get(0))
}

/// The first admin, if there is none: whoever comes second gets nothing.
pub async fn insert_first(
    client: &impl GenericClient,
    email: &str,
    hash: &str,
) -> Result<Option<String>> {
    let id = users::new_id();
    let made = client
        .execute(
            "WITH one AS MATERIALIZED (SELECT pg_advisory_xact_lock(hashtext('auth first \
                admin'))) INSERT INTO auth.admins (id, email, password) \
                SELECT $1, $2, $3 FROM one WHERE NOT EXISTS (SELECT 1 FROM auth.admins)",
            &[&id, &email, &hash],
        )
        .await?;
    Ok((made == 1).then_some(id))
}
