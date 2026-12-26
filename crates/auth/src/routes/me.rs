//! Someone's own account.

use axum::Json;
use kernel::{Ctx, Error, Result, events::Events};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    history::{self, Entry},
    mail::not_too_many,
    passwords::locked_out,
    service::{Body, Svc, unprocessable},
    sessions,
    users::{self, User},
};

/// `GET /auth/v1/user`: who is signed in.
pub async fn me(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    Ok(Json(own_view(
        &svc.me(&svc.app.db().await?, &ctx).await?,
        &ctx,
    )?))
}

/// Someone as they see themselves, with the session they are in.
fn own_view(user: &User, ctx: &Ctx) -> Result<Value> {
    let (mut view, caller) = (user.view(), ctx.user()?);
    view["aal"] = json!(caller.aal);
    view["session_id"] = json!(caller.session);
    Ok(view)
}

/// What someone changes. Fields left out stay as they are.
#[derive(Deserialize)]
pub struct Change {
    name: Option<String>,
    avatar_url: Option<String>,
    username: Option<String>,
    data: Option<Value>,
    password: Option<String>,
    current_password: Option<String>,
    email: Option<String>,
    redirect_to: Option<String>,
}

/// `PATCH /auth/v1/user`: changes one's own profile, password or address.
///
/// A new password or address needs the current password, and the second step where there is one:
/// either takes the account over, so a token by itself is not enough. A new address counts once it
/// is confirmed.
pub async fn change_me(svc: Svc, ctx: Ctx, Body(sent): Body<Change>) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let user = svc.me(&svc.app.db().await?, &ctx).await?;
    let name = sent.name.as_deref().map(users::name).transpose()?;
    let avatar = sent.avatar_url.as_deref().map(users::avatar).transpose()?;
    let username = sent.username.as_deref().map(users::username).transpose()?;
    if let Some(data) = &sent.data {
        users::metadata(data)?;
    }
    let new_email = sent
        .email
        .as_deref()
        .map(users::email)
        .transpose()?
        .filter(|e| Some(e) != user.email.as_ref());
    let redirect = settings.redirect(sent.redirect_to.as_deref())?;
    if user.anonymous && (new_email.is_some() || sent.password.is_some()) {
        return Err(Error::conflict("A guest makes a full account first.").code("anonymous"));
    }
    if new_email.is_some() || sent.password.is_some() {
        svc.second_step(&ctx, &user)?;
    }
    if let Some(email) = &new_email {
        settings.email_refused(email)?;
        not_too_many(&svc, email)?;
    }
    let mut hash = None;
    if let Some(password) = &sent.password {
        settings
            .password_policy
            .check(password, user.email.as_deref().unwrap_or_default())?;
    }
    // either one takes the account over, so a token by itself is not enough
    if (sent.password.is_some() || new_email.is_some()) && user.password.is_some() {
        let about = user.email.as_deref().unwrap_or(&user.id);
        let current = sent
            .current_password
            .as_deref()
            .filter(|p| !p.is_empty())
            .ok_or_else(|| {
                Error::invalid(
                    "Send current_password too: a new email address or password needs it.",
                )
                .code("current_password_needed")
            })?;
        locked_out(&svc, &settings, about)?;
        if !svc
            .passwords
            .check(current, user.password.as_deref())
            .await?
        {
            let what = if sent.password.is_some() {
                "password_changed"
            } else {
                "email_changed"
            };
            history::note(
                &svc.app.db().await?,
                &ctx,
                false,
                Entry::of(what, "account", &user).because("wrong current password"),
            )
            .await?;
            return Err(Error::invalid("The current password is not right.").code("wrong_password"));
        }
        svc.forgive("password", about);
    }
    if let Some(password) = &sent.password {
        hash = Some(svc.passwords.hash(password).await?);
    }
    let mut changed = Vec::new();
    for (yes, what) in [
        (name.is_some(), "name"),
        (avatar.is_some(), "avatar_url"),
        (username.is_some(), "username"),
        (sent.data.is_some(), "user_metadata"),
        (hash.is_some(), "password"),
        (new_email.is_some(), "email (pending confirmation)"),
    ] {
        if yes {
            changed.push(what);
        }
    }
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    // the password must still be the one that was checked
    let done = tx
        .execute(
            "UPDATE auth.users SET name = coalesce($2, name), \
                avatar_url = CASE WHEN $3 THEN $4 ELSE avatar_url END, \
                username = coalesce($5, username), user_metadata = user_metadata || \
                coalesce($6::jsonb, '{}'), password = coalesce($7, password), \
                password_changed_at = CASE WHEN $7::text IS NOT NULL THEN now() ELSE \
                password_changed_at END, updated_at = now() \
                WHERE id = $1 AND ($7::text IS NULL OR password IS NOT DISTINCT FROM $8)",
            &[
                &user.id,
                &name,
                &avatar.is_some(),
                &avatar.flatten(),
                &username,
                &sent.data,
                &hash,
                &user.password,
            ],
        )
        .await
        .map_err(|e| {
            if e.code().is_some_and(|c| c.code() == "23505") {
                Error::conflict("That username is taken.").code("username_taken")
            } else {
                e.into()
            }
        })?;
    if done == 0 {
        return Err(
            Error::conflict("The account changed in the meantime. Try again.").code("try_again"),
        );
    }
    let kept: i32 = tx
        .query_one(
            "SELECT octet_length(user_metadata::text) FROM auth.users WHERE id = $1",
            &[&user.id],
        )
        .await?
        .get(0);
    if kept > 64 << 10 {
        return Err(unprocessable("Profile data takes at most 64 KB."));
    }
    let mut over = sessions::Ended::default();
    if hash.is_some() {
        over = sessions::end(
            &tx,
            "user_id = $1 AND id <> $2",
            &[&user.id, &ctx.user()?.session],
        )
        .await?;
        history::note(
            &tx,
            &ctx,
            true,
            Entry::of("password_changed", "account", &user),
        )
        .await?;
        if let Some(email) = &user.email {
            svc.queue_mail(&tx, "password_changed", email, json!({}))
                .await?;
        }
    }
    if let Some(email) = &new_email {
        svc.queue_mail(
            &tx,
            "email_change",
            email,
            json!({"user_id": user.id, "redirect_to": redirect}),
        )
        .await?;
    }
    if !changed.is_empty() {
        Events::emit(
            &tx,
            "auth.user.updated",
            &json!({"user_id": user.id, "changed": changed}),
            Some(&user.id),
            0,
        )
        .await?;
    }
    tx.commit().await?;
    drop(client);
    svc.ended(over).await?;
    svc.app.events.wake();
    let mut view = own_view(&svc.me(&svc.app.db().await?, &ctx).await?, &ctx)?;
    view["changed"] = json!(changed);
    Ok(Json(view))
}
