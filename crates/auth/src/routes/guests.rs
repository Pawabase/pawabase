//! Guests: accounts without an address, that can become full ones.

use axum::{
    Json,
    http::StatusCode,
    response::{IntoResponse, Response},
};
use kernel::{Ctx, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    codes, hooks,
    mail::{must_confirm, not_too_many},
    service::{Body, Svc},
    sessions::Proof,
    users::{self, New, User, full_account},
};

/// `POST /auth/v1/anonymous`: an account without an address, for trying an app out.
pub async fn anonymous(svc: Svc, ctx: Ctx) -> Result<Response> {
    svc.slow(&ctx, "guest", 10)?;
    let settings = svc.settings().await?;
    if !settings.methods.anonymous {
        return Err(Error::forbidden("Guests are turned off.").code("anonymous_disabled"));
    }
    hooks::before_signup(
        settings.hooks.before_signup.as_deref(),
        json!({
            "email": null,
            "name": "",
            "user_metadata": {},
            "method": "anonymous",
            "ip": ctx.ip,
        }),
    )
    .await?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let user = users::create(
        &tx,
        &settings,
        New {
            anonymous: true,
            method: "anonymous".into(),
            ..Default::default()
        },
        None,
    )
    .await?;
    tx.commit().await?;
    drop(client);
    svc.app.events.wake();
    Ok((
        StatusCode::CREATED,
        Json(
            svc.sign_in(
                &ctx,
                &user,
                Proof {
                    method: "anonymous",
                    aal: "aal1",
                    org: None,
                },
            )
            .await?,
        ),
    )
        .into_response())
}

/// What a guest needs to become a full account.
#[derive(Deserialize)]
pub struct Upgrade {
    email: String,
    password: Option<String>,
    name: Option<String>,
    redirect_to: Option<String>,
}

/// `POST /auth/v1/anonymous/upgrade`: a guest gives an address, and keeps everything they have.
pub async fn upgrade(svc: Svc, ctx: Ctx, Body(sent): Body<Upgrade>) -> Result<Json<Value>> {
    svc.slow(&ctx, "signup", 20)?;
    let settings = svc.settings().await?;
    let user = svc.me(&svc.app.db().await?, &ctx).await?;
    if !user.anonymous {
        return Err(Error::conflict("This is a full account already.").code("not_anonymous"));
    }
    if !settings.signup_enabled {
        return Err(Error::forbidden("Signing up is turned off.").code("signup_disabled"));
    }
    let email = users::email(&sent.email)?;
    let redirect = settings.redirect(sent.redirect_to.as_deref())?;
    let name = sent.name.as_deref().map(users::name).transpose()?;
    settings.email_refused(&email)?;
    if let Some(password) = &sent.password {
        settings.password_policy.check(password, &email)?;
    }
    not_too_many(&svc, &email)?;
    hooks::before_signup(
        settings.hooks.before_signup.as_deref(),
        json!({
            "email": email,
            "name": name,
            "user_metadata": user.user_metadata,
            "method": "upgrade",
            "ip": ctx.ip,
        }),
    )
    .await?;
    let hash = match &sent.password {
        Some(password) => Some(svc.passwords.hash(password).await?),
        None => None,
    };
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    if must_confirm(&svc, &settings) {
        // they stay a guest until the address is confirmed
        let waiting = codes::put(
            &tx,
            codes::SIGNUP,
            None,
            Some(&user.id),
            Some(&email),
            &json!({"password": hash, "name": name}),
        )
        .await?;
        svc.queue_mail(
            &tx,
            "signup",
            &email,
            json!({"code": waiting, "redirect_to": redirect}),
        )
        .await?;
    } else {
        full_account(
            &tx,
            &settings,
            &user.id,
            &email,
            hash.as_deref(),
            name.as_deref(),
            false,
        )
        .await?;
        svc.queue_mail(&tx, "verify", &email, json!({"redirect_to": redirect}))
            .await?;
    }
    tx.commit().await?;
    svc.app.events.wake();
    let user = User::by_id(&client, &user.id)
        .await?
        .ok_or_else(|| Error::not_found("This account is gone."))?;
    Ok(Json(
        json!({"user": user.view(), "verification_sent": true}),
    ))
}
