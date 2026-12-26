//! New accounts.

use axum::{
    Json,
    http::StatusCode,
    response::{IntoResponse, Response},
};
use chrono::Utc;
use kernel::{Ctx, Error, Result};
use serde::Deserialize;
use serde_json::{Map, Value, json};

use crate::{
    codes, hooks,
    mail::{must_confirm, not_too_many},
    service::{Body, Svc},
    sessions::Proof,
    users::{self, New},
};

/// Who signs up.
#[derive(Deserialize)]
pub struct SignUp {
    email: String,
    password: String,
    username: Option<String>,
    #[serde(default)]
    name: String,
    #[serde(default)]
    data: Map<String, Value>,
    redirect_to: Option<String>,
}

/// `POST /auth/v1/signup`: makes an account.
///
/// Where addresses must be confirmed, the account waits until that is done, and the answer is the
/// same whether or not the address has one already. Otherwise a session comes back.
pub async fn sign_up(svc: Svc, ctx: Ctx, Body(sent): Body<SignUp>) -> Result<Response> {
    svc.slow(&ctx, "signup", 20)?;
    let settings = svc.settings().await?;
    if !settings.signup_enabled || !settings.methods.password {
        return Err(Error::forbidden("Signing up is turned off.").code("signup_disabled"));
    }
    let email = users::email(&sent.email)?;
    let redirect = settings.redirect(sent.redirect_to.as_deref())?;
    let (name, data) = (users::name(&sent.name)?, Value::Object(sent.data));
    users::metadata(&data)?;
    let username = sent
        .username
        .as_deref()
        .filter(|u| !u.is_empty())
        .map(users::username)
        .transpose()?;
    settings.email_refused(&email)?;
    settings.password_policy.check(&sent.password, &email)?;
    not_too_many(&svc, &email)?;
    hooks::before_signup(
        settings.hooks.before_signup.as_deref(),
        json!({
            "email": email,
            "name": name,
            "user_metadata": data,
            "method": "password",
            "ip": ctx.ip,
        }),
    )
    .await?;
    if let Some(name) = &username
        && svc
            .app
            .db()
            .await?
            .query_opt(
                "SELECT 1 FROM auth.users WHERE lower(username) = $1",
                &[name],
            )
            .await?
            .is_some()
    {
        return Err(Error::conflict("That username is taken.")
            .code("username_taken")
            .details(json!([{"field": "username", "message": "is taken"}])));
    }
    let hash = svc.passwords.hash(&sent.password).await?;
    if must_confirm(&svc, &settings) {
        // the account is made when the address is confirmed; until then the same is done and said
        // whether or not there is one
        let (id, username) = (
            users::new_id(),
            username.unwrap_or_else(|| users::made_up_username(&email)),
        );
        let mut client = svc.app.db().await?;
        let tx = client.transaction().await?;
        let waiting = codes::put(
            &tx,
            codes::SIGNUP,
            None,
            None,
            Some(&email),
            &json!({
                "id": id,
                "password": hash,
                "username": username,
                "name": name,
                "user_metadata": data,
            }),
        )
        .await?;
        svc.queue_mail(
            &tx,
            "signup",
            &email,
            json!({"code": waiting, "redirect_to": redirect}),
        )
        .await?;
        tx.commit().await?;
        let user = json!({
            "id": id,
            "email": email,
            "username": username,
            "name": name,
            "avatar_url": null,
            "email_verified": false,
            "email_verified_at": null,
            "user_metadata": data,
            "app_metadata": {},
            "roles": [],
            "mfa_enabled": false,
            "is_anonymous": false,
            "identities": [],
            "created_at": Utc::now(),
            "last_sign_in_at": null,
        });
        return Ok((
            StatusCode::CREATED,
            Json(json!({"user": user, "session": null, "verification_required": true})),
        )
            .into_response());
    }
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let user = users::create(
        &tx,
        &settings,
        New {
            email: Some(email.clone()),
            password_hash: Some(hash),
            username,
            name,
            user_metadata: data,
            method: "password".into(),
            ..Default::default()
        },
        None,
    )
    .await?;
    if svc.app.can_mail() {
        svc.queue_mail(&tx, "verify", &email, json!({"redirect_to": redirect}))
            .await?;
    }
    tx.commit().await?;
    drop(client);
    svc.app.events.wake();
    let mut answer = svc
        .sign_in(
            &ctx,
            &user,
            Proof {
                method: "password",
                aal: "aal1",
                org: None,
            },
        )
        .await?;
    answer["verification_required"] = json!(false);
    Ok((StatusCode::CREATED, Json(answer)).into_response())
}
