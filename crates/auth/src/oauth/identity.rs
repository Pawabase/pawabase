//! Which account a provider's account belongs to.

use deadpool_postgres::GenericClient;
use kernel::{Ctx, Error, Result, events::Events};
use serde_json::json;

use super::{profile::Profile, trip::Trip};
use crate::{
    codes::spent,
    history::{self, Entry},
    hooks,
    mail::{must_confirm, not_too_many},
    service::Svc,
    users::{self, New, User},
};

/// Writes down that a provider's account opens this one.
pub async fn add_identity(
    client: &impl GenericClient,
    user: &str,
    provider: &str,
    profile: &Profile,
    email: Option<&str>,
) -> Result<()> {
    let made = client
        .execute(
            "INSERT INTO auth.identities (user_id, provider, subject, email, \
                last_sign_in_at) VALUES ($1, $2, $3, $4, now()) \
                ON CONFLICT (provider, subject) DO NOTHING",
            &[&user, &provider, &profile.subject, &email],
        )
        .await?;
    if made == 0 {
        return Err(
            Error::conflict("That account belongs to someone here already. Try again.")
                .code("identity_already_linked"),
        );
    }
    Events::emit(
        client,
        "auth.identity.linked",
        &json!({"user_id": user, "provider": provider}),
        Some(user),
        0,
    )
    .await?;
    Ok(())
}

/// Someone whose provider account is new here: theirs is an account with the same address only when
/// both sides know the address is really theirs. Otherwise whoever makes an account with someone
/// else's address first would share it with them later.
pub async fn newcomer(
    svc: &Svc,
    ctx: &Ctx,
    provider: &str,
    profile: &Profile,
    email: Option<String>,
    confirmed: bool,
    trip: &Trip,
) -> Result<User> {
    let settings = svc.settings().await?;
    let method = format!("oauth:{provider}");
    let email = email.ok_or_else(|| {
        Error::invalid("The provider gave no email address.").code("email_required")
    })?;
    let known = User::by_email(&svc.app.db().await?, &email).await?;
    let check_mail = || {
        Error::forbidden("Confirm your email address first: a mail is on its way.")
            .code("email_not_verified")
    };
    if let Some(user) = known {
        if confirmed && user.email_verified_at.is_some() {
            let mut client = svc.app.db().await?;
            let tx = client.transaction().await?;
            add_identity(&tx, &user.id, provider, profile, Some(&email)).await?;
            history::note(
                &tx,
                ctx,
                true,
                Entry {
                    kind: "identity_linked",
                    method: &method,
                    user: Some(&user.id),
                    email: Some(&email),
                    reason: None,
                },
            )
            .await?;
            tx.commit().await?;
            svc.app.events.wake();
            return User::by_id(&client, &user.id).await?.ok_or_else(spent);
        }
        if confirmed {
            // the address is theirs, the account may be someone else's: a new password through the
            // mail makes it theirs
            not_too_many(svc, &email)?;
            svc.queue_mail(
                &svc.app.db().await?,
                "recovery",
                &email,
                json!({"redirect_to": trip.to}),
            )
            .await?;
            return Err(check_mail());
        }
        // said the same whether or not there is an account, where nobody gets in without confirming
        if !must_confirm(svc, &settings) {
            return Err(users::taken());
        }
        not_too_many(svc, &email)?;
        svc.queue_mail(&svc.app.db().await?, "account_exists", &email, json!({}))
            .await?;
        return Err(check_mail());
    }
    if !settings.signup_enabled {
        return Err(Error::forbidden("Signing up is turned off.").code("signup_disabled"));
    }
    settings.email_refused(&email)?;
    let name: String = profile
        .name
        .chars()
        .filter(|c| !c.is_control())
        .take(200)
        .collect();
    hooks::before_signup(
        settings.hooks.before_signup.as_deref(),
        json!({
            "email": email,
            "name": name,
            "user_metadata": {},
            "method": method,
            "ip": ctx.ip,
        }),
    )
    .await?;
    let hold = !confirmed && must_confirm(svc, &settings);
    if hold {
        not_too_many(svc, &email)?;
    }
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let user = users::create(
        &tx,
        &settings,
        New {
            email: Some(email.clone()),
            name,
            avatar_url: profile
                .picture
                .as_deref()
                .and_then(|p| users::avatar(p).ok())
                .flatten(),
            verified: confirmed,
            method: method.clone(),
            ..Default::default()
        },
        None,
    )
    .await?;
    add_identity(&tx, &user.id, provider, profile, Some(&email)).await?;
    if hold {
        svc.queue_mail(&tx, "verify", &email, json!({"redirect_to": trip.to}))
            .await?;
    }
    tx.commit().await?;
    svc.app.events.wake();
    if hold {
        return Err(check_mail());
    }
    User::by_id(&client, &user.id).await?.ok_or_else(spent)
}
