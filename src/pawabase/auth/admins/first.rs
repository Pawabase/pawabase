//! The first admin of a project, whom nobody could have made.

use crate::engine::{
    Error, Result,
    crypto::{sha256, word},
};
use ax1s_db::{Executor, sql};

use crate::auth::{config::PasswordPolicy, service::Svc, users};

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
    check_leaks: false,
    history: 0,
    max_age_days: 0,
};

/// A project without admins gets its first from the settings, or a code in the log that makes one.
pub async fn first(svc: &Svc) -> Result<()> {
    let db = &svc.app.db;
    if any(db).await? {
        return Ok(());
    }
    if let (Some(email), Some(password)) =
        (&svc.app.settings.admin_email, &svc.app.settings.admin_password)
    {
        let email = users::email(email)
            .map_err(|_| Error::invalid("ADMIN_EMAIL is not an email address"))?;
        if POLICY.check(password, &email).is_err() {
            return Err(Error::invalid(format!(
                "ADMIN_PASSWORD needs at least {} characters, and not to be the address",
                POLICY.min_length
            )));
        }
        let hash = svc.passwords.hash(password).await?;
        if insert_first(db, &email, &hash).await?.is_some() {
            tracing::info!("made the first Studio admin from ADMIN_EMAIL");
        }
        return Ok(());
    }
    let code = word(18);
    db.run(sql!("DELETE FROM auth.codes WHERE purpose = {FIRST}")).await?;
    db.run(sql!(
        "INSERT INTO auth.codes (id, purpose, hash, expires_at) \
                VALUES ({crate::engine::id()}, {FIRST}, {sha256(&code)}, now() + interval '7 days')"
    ))
    .await?;
    tracing::warn!(
        code,
        "nobody can use Studio yet: open it and make the first admin with this code. \
            It works once, for a week or until the next start"
    );
    Ok(())
}

/// Whether there is an admin.
pub async fn any(db: &dyn Executor) -> Result<bool> {
    Ok(db.value(sql!("SELECT EXISTS (SELECT 1 FROM auth.admins)")).await?)
}

/// The first admin, if there is none: whoever comes second gets nothing.
pub async fn insert_first(db: &dyn Executor, email: &str, hash: &str) -> Result<Option<String>> {
    let id = users::new_id();
    let made = db
        .run(sql!(
            "WITH one AS MATERIALIZED (SELECT pg_advisory_xact_lock(hashtext('auth first \
                admin'))) INSERT INTO auth.admins (id, email, password) \
                SELECT {id}, {email}, {hash} FROM one WHERE NOT EXISTS (SELECT 1 FROM auth.admins)"
        ))
        .await?;
    Ok((made == 1).then_some(id))
}
