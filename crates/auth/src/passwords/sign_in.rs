//! Signing in with an email address and a password.

use std::time::Duration;

use kernel::{Ctx, Error, Result};

use crate::{
    config,
    history::{self, Entry},
    mail::must_confirm,
    service::Svc,
    users::User,
};

/// Whose email and password these are.
///
/// Everything that can go wrong before the password was right looks the same and takes as long, so
/// nobody learns who has an account.
pub async fn by_password(svc: &Svc, ctx: &Ctx, email: &str, password: &str) -> Result<User> {
    let settings = svc.settings().await?;
    if !settings.methods.password {
        return Err(
            Error::forbidden("Signing in with a password is turned off.").code("password_disabled"),
        );
    }
    let email = email.trim().to_ascii_lowercase();
    if let Err(error) = locked_out(svc, &settings, &email) {
        note_failure(svc, ctx, &email, None, "too many tries").await?;
        return Err(error);
    }
    let user = User::by_email(&svc.app.db().await?, &email).await?;
    let good = svc
        .passwords
        .check(password, user.as_ref().and_then(|u| u.password.as_deref()))
        .await?;
    let user = match user {
        Some(user) if good => user,
        other => {
            note_failure(
                svc,
                ctx,
                &email,
                other.as_ref().map(|u| u.id.as_str()),
                "wrong email or password",
            )
            .await?;
            return Err(
                Error::invalid("The email or password is not right.").code("invalid_credentials")
            );
        }
    };
    svc.forgive("password", &email);
    // whoever is told this knew the password
    if let Err(error) = user.open() {
        note_failure(svc, ctx, &email, Some(&user.id), "blocked").await?;
        return Err(error);
    }
    if must_confirm(svc, &settings) && user.email_verified_at.is_none() {
        return Err(
            Error::forbidden("Confirm your email address first.").code("email_not_verified")
        );
    }
    Ok(user)
}

/// Counts a try at an account's password, whether or not there is such an account.
pub fn locked_out(svc: &Svc, settings: &config::Settings, email: &str) -> Result<()> {
    svc.most(
        "password",
        email,
        settings.lockout.attempts,
        Duration::from_secs(settings.lockout.minutes * 60),
    )
    .map_err(|e| Error {
        retry_after: e.retry_after,
        ..Error::too_many(
            "Too many tries. Wait a while, or ask for a new password.",
            60,
        )
        .code("locked_out")
    })
}

/// Writes a refused sign-in down.
async fn note_failure(
    svc: &Svc,
    ctx: &Ctx,
    email: &str,
    user: Option<&str>,
    reason: &str,
) -> Result<()> {
    let email: String = email.chars().take(254).collect();
    history::note(
        &svc.app.db().await?,
        ctx,
        false,
        Entry {
            kind: "sign_in",
            method: "password",
            user,
            email: Some(&email),
            reason: Some(reason),
        },
    )
    .await
}
