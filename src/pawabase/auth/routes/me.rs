//! Someone's own account.

use crate::engine::Json;
use crate::engine::{Ctx, Error, Result, events::Events};
use ax1s_db::sql;
use ax1s_http::{get, patch, post};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    config::Settings,
    history::{self, Entry},
    keys::KEY_SESSION,
    mail::not_too_many,
    passwords::{keep_old, locked_out},
    service::{Body, Svc, unprocessable},
    sessions,
    signup::phone,
    users::{self, User},
};

/// `GET /auth/v1/user`: who is signed in.
#[get("/auth/v1/user")]
pub async fn me(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let caller = ctx.user()?;
    // a key of one's own may ask who it is
    let user = if caller.session.starts_with(KEY_SESSION) {
        User::by_id(&svc.app.db, &caller.id)
            .await?
            .ok_or_else(|| Error::unauthorized("This account is gone.").code("session_ended"))?
    } else {
        svc.me(&svc.app.db, &ctx).await?
    };
    Ok(Json(own_view(&settings, &user, &ctx)?))
}

/// Someone as they see themselves, with the session they are in.
fn own_view(settings: &Settings, user: &User, ctx: &Ctx) -> Result<Value> {
    let (mut view, caller) = (user.view(), ctx.user()?);
    view["aal"] = json!(caller.aal);
    view["session_id"] = json!(caller.session);
    view["terms_due"] = json!(settings.terms.due(user));
    Ok(view)
}

/// What someone changes. Fields left out stay as they are.
#[derive(Deserialize)]
pub struct Change {
    name: Option<String>,
    avatar_url: Option<String>,
    username: Option<String>,
    phone: Option<String>,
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
#[patch("/auth/v1/user")]
pub async fn change_me(svc: Svc, ctx: Ctx, Body(sent): Body<Change>) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let user = svc.me(&svc.app.db, &ctx).await?;
    let name = sent.name.as_deref().map(users::name).transpose()?;
    let avatar = sent.avatar_url.as_deref().map(users::avatar).transpose()?;
    let username = sent.username.as_deref().map(users::username).transpose()?;
    let data = match sent.data {
        Some(data) => {
            let given = users::metadata(&data)?.clone();
            Some(Value::Object(settings.signup_form.update(given, &user.user_metadata)?))
        }
        None => None,
    };
    let phone = match sent.phone.as_deref().map(str::trim) {
        None => None,
        Some("") if settings.signup_form.signs_in_with("phone") => {
            return Err(unprocessable("People sign in here with their phone number."));
        }
        Some("") => Some(None),
        Some(given) => Some(Some(
            phone(given).ok_or_else(|| unprocessable("A valid phone number is needed."))?,
        )),
    };
    for (key, before, after) in [
        ("name", Some(&user.name), name.as_deref()),
        ("username", Some(&user.username), username.as_deref()),
        ("phone", user.phone.as_ref(), phone.as_ref().map(|p| p.as_deref().unwrap_or_default())),
    ] {
        let locked = settings.signup_form.locked.iter().any(|l| l == key);
        if locked
            && after.is_some()
            && before.is_some_and(|b| !b.is_empty())
            && before.map(String::as_str) != after
        {
            return Err(Error::forbidden(format!("Only an administrator can change your {key}."))
                .code("field_locked"));
        }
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
    // either one takes the account over, so a token by itself is not enough
    if (sent.password.is_some() || new_email.is_some()) && user.password.is_some() {
        let about = user.email.as_deref().unwrap_or(&user.id);
        let current =
            sent.current_password.as_deref().filter(|p| !p.is_empty()).ok_or_else(|| {
                Error::invalid(
                    "Send current_password too: a new email address or password needs it.",
                )
                .code("current_password_needed")
            })?;
        locked_out(&svc, &settings, about)?;
        if !svc.passwords.check(current, user.password.as_deref()).await? {
            let what = if sent.password.is_some() { "password_changed" } else { "email_changed" };
            history::note(
                &svc.app.db,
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
        let email = user.email.as_deref().unwrap_or_default();
        hash = Some(svc.new_hash(&settings, password, email, Some(&user)).await?);
    }
    let mut changed = Vec::new();
    for (yes, what) in [
        (name.is_some(), "name"),
        (avatar.is_some(), "avatar_url"),
        (username.is_some(), "username"),
        (phone.is_some(), "phone"),
        (data.is_some(), "user_metadata"),
        (hash.is_some(), "password"),
        (new_email.is_some(), "email (pending confirmation)"),
    ] {
        if yes {
            changed.push(what);
        }
    }
    let db = &svc.app.db;
    let tx = db.begin().await?;
    if hash.is_some() {
        keep_old(&tx, &settings, &user.id).await?;
    }
    // the password must still be the one that was checked
    let done = tx
        .run(sql!("UPDATE auth.users SET name = coalesce({name}, name), \
                avatar_url = CASE WHEN {avatar.is_some()} THEN {avatar.flatten()} ELSE avatar_url END, \
                username = coalesce({username}, username), \
                phone = CASE WHEN {phone.is_some()} THEN {phone.clone().flatten()} ELSE phone END, user_metadata = user_metadata || \
                coalesce({data}::jsonb, '{{}}'), password = coalesce({hash}, password), \
                password_changed_at = CASE WHEN {hash}::text IS NOT NULL THEN now() ELSE \
                password_changed_at END, updated_at = now() \
                WHERE id = {user.id} AND ({hash}::text IS NULL OR password IS NOT DISTINCT FROM {user.password})"))
        .await
        .map_err(|e| {
            if e.code_str() == "unique" {
                Error::conflict("Someone has that username or phone number already.")
                    .code("already_exists")
            } else {
                e.into()
            }
        })?;
    if done == 0 {
        return Err(
            Error::conflict("The account changed in the meantime. Try again.").code("try_again")
        );
    }
    let kept: i32 = tx
        .value(sql!(
            "SELECT octet_length(user_metadata::text) FROM auth.users WHERE id = {user.id}"
        ))
        .await?;
    if kept > 64 << 10 {
        return Err(unprocessable("Profile data takes at most 64 KB."));
    }
    let mut over = sessions::Ended::default();
    if hash.is_some() {
        over = sessions::end(&tx, "user_id = $1 AND id <> $2", &[&user.id, &ctx.user()?.session])
            .await?;
        history::note(&tx, &ctx, true, Entry::of("password_changed", "account", &user)).await?;
        if let Some(email) = &user.email {
            svc.queue_mail(&tx, "password_changed", email, json!({})).await?;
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
    drop(db);
    svc.ended(over).await?;
    svc.app.events.wake();
    let mut view = own_view(&settings, &svc.me(&svc.app.db, &ctx).await?, &ctx)?;
    view["changed"] = json!(changed);
    Ok(Json(view))
}

/// `POST /auth/v1/user/terms`: whoever is signed in accepts the terms as they are now.
#[post("/auth/v1/user/terms")]
pub async fn accept_terms(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let db = &svc.app.db;
    let user = svc.me(db, &ctx).await?;
    if let Some(consent) = settings.terms.consent() {
        db.run(sql!(
            "UPDATE auth.users SET app_metadata = app_metadata || \
                jsonb_build_object('consent', {consent}::jsonb), updated_at = now() \
                WHERE id = {user.id}"
        ))
        .await?;
        history::note(db, &ctx, true, Entry::of("terms_accepted", "account", &user)).await?;
    }
    Ok(Json(own_view(&settings, &svc.me(db, &ctx).await?, &ctx)?))
}
