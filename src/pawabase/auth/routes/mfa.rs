//! The second step: an authenticator app, codes by email, and recovery codes for when both are
//! gone.

use crate::engine::Json;
use crate::engine::{Ctx, Error, Result, events::Events};
use ax1s_http::{get, post};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    codes::{self, spent},
    history::{self, Entry},
    mail::not_too_many,
    mfa::{fresh_codes, kinds, offered, prove, remove, waiting},
    service::{Body, Svc},
    sessions::Proof,
    users::User,
};

/// A code.
#[derive(Deserialize)]
pub struct Given {
    code: String,
}

/// The token of a sign-in that waits for its second step.
#[derive(Deserialize)]
pub struct Asked {
    mfa_token: String,
}

/// The token of a sign-in that waits for one to be set up, and which kind.
#[derive(Deserialize)]
pub struct Start {
    mfa_token: String,
    method: String,
}

/// The same token, with the first code.
#[derive(Deserialize)]
pub struct Complete {
    mfa_token: String,
    code: String,
    org: Option<String>,
}

/// `GET /auth/v1/mfa`: what someone has, and what they can set up.
#[get("/auth/v1/mfa")]
pub async fn status(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    let left: i64 = client
        .query_one(
            "SELECT count(*) FROM auth.recovery_codes \
                WHERE user_id = $1 AND used_at IS NULL",
            &[&user.id],
        )
        .await?
        .get(0);
    Ok(Json(json!({
        "enabled": user.mfa,
        "aal": ctx.user()?.aal,
        "factors": kinds(&client, &user.id).await?,
        "methods": offered(&settings),
        "required": settings.mfa.required,
        "recovery_codes_remaining": left,
    })))
}

/// `POST /auth/v1/mfa/totp/enroll`: starts setting up an app.
#[post("/auth/v1/mfa/totp/enroll")]
pub async fn enroll(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    start(svc, ctx, "totp").await
}

/// `POST /auth/v1/mfa/email/enroll`: starts setting up codes by email.
#[post("/auth/v1/mfa/email/enroll")]
pub async fn enroll_email(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    start(svc, ctx, "email").await
}

/// What both have in common.
pub async fn start(svc: Svc, ctx: Ctx, method: &str) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    svc.second_step(&ctx, &user)?;
    svc.begin(&client, &settings, &user, method).await.map(Json)
}

/// `POST /auth/v1/mfa/totp/verify`: the first code: from now on it counts. Recovery codes come back
/// when there were none.
#[post("/auth/v1/mfa/totp/verify")]
pub async fn confirm(svc: Svc, ctx: Ctx, Body(sent): Body<Given>) -> Result<Json<Value>> {
    let mut client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    svc.second_step(&ctx, &user)?;
    svc.mfa_tries(&user.id)?;
    let codes = svc.confirm_factor(&mut client, &user, &sent.code).await?;
    svc.mfa_good(&user.id);
    client
        .execute("UPDATE auth.sessions SET aal = 'aal2' WHERE id = $1", &[&ctx.user()?.session])
        .await?;
    history::note(&client, &ctx, true, Entry::of("mfa_enabled", "account", &user)).await?;
    Ok(Json(json!({"enabled": true, "recovery_codes": codes})))
}

/// `POST /auth/v1/mfa/verify`: someone already signed in shows their second step. The next token
/// says so.
#[post("/auth/v1/mfa/verify")]
pub async fn step_up(svc: Svc, ctx: Ctx, Body(sent): Body<Given>) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    prove(&svc, &ctx, &client, &user, &sent.code).await?;
    client
        .execute("UPDATE auth.sessions SET aal = 'aal2' WHERE id = $1", &[&ctx.user()?.session])
        .await?;
    Ok(Json(json!({"aal": "aal2"})))
}

/// `POST /auth/v1/mfa/challenge`: sends a code for a sign-in that waits.
#[post("/auth/v1/mfa/challenge")]
pub async fn send_code(svc: Svc, ctx: Ctx, Body(sent): Body<Asked>) -> Result<Json<Value>> {
    svc.slow(&ctx, "mail", 10)?;
    let client = svc.app.db().await?;
    let id = codes::look(&client, codes::MFA, &sent.mfa_token).await?.user_id.ok_or_else(spent)?;
    let user = User::by_id(&client, &id).await?.ok_or_else(spent)?;
    if !kinds(&client, &id).await?.iter().any(|k| k == "email") {
        return Err(Error::invalid("This account has no codes by email.").code("no_email_codes"));
    }
    let email = user.email.as_deref().ok_or_else(spent)?;
    not_too_many(&svc, email)?;
    svc.queue_mail(&client, "mfa_code", email, json!({"user_id": id})).await?;
    Ok(Json(json!({"sent": true})))
}

/// `POST /auth/v1/mfa/setup/start`: as enrolling, for someone who must set one up before they get
/// in.
#[post("/auth/v1/mfa/setup/start")]
pub async fn setup_start(svc: Svc, ctx: Ctx, Body(sent): Body<Start>) -> Result<Json<Value>> {
    svc.slow(&ctx, "signin", 30)?;
    let settings = svc.settings().await?;
    let client = svc.app.db().await?;
    let user = waiting(&client, &sent.mfa_token).await?.0;
    svc.begin(&client, &settings, &user, &sent.method).await.map(Json)
}

/// `POST /auth/v1/mfa/setup/complete`: the first code, and the end of that sign-in.
#[post("/auth/v1/mfa/setup/complete")]
pub async fn setup_complete(svc: Svc, ctx: Ctx, Body(sent): Body<Complete>) -> Result<Json<Value>> {
    svc.slow(&ctx, "signin", 30)?;
    let mut client = svc.app.db().await?;
    let (user, about) = waiting(&client, &sent.mfa_token).await?;
    svc.mfa_tries(&user.id)?;
    let codes = svc.confirm_factor(&mut client, &user, &sent.code).await?;
    codes::take(&client, codes::MFA_SETUP, &sent.mfa_token).await?;
    history::note(&client, &ctx, true, Entry::of("mfa_enabled", "setup", &user)).await?;
    let user = User::by_id(&client, &user.id).await?.ok_or_else(spent)?;
    drop(client);
    svc.mfa_good(&user.id);
    let org = sent.org.or_else(|| about["org"].as_str().map(str::to_owned));
    let mut answer = svc
        .sign_in(
            &ctx,
            &user,
            Proof {
                method: about["method"].as_str().unwrap_or("password"),
                aal: "aal2",
                org: org.as_deref(),
            },
        )
        .await?;
    answer["recovery_codes"] = json!(codes);
    Ok(Json(answer))
}

/// `POST /auth/v1/mfa/disable`: takes the second step away; it has to be shown once more.
#[post("/auth/v1/mfa/disable")]
pub async fn disable(svc: Svc, ctx: Ctx, Body(sent): Body<Given>) -> Result<Json<Value>> {
    let mut client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    if !user.mfa {
        return Ok(Json(json!({"enabled": false})));
    }
    prove(&svc, &ctx, &client, &user, &sent.code).await?;
    let tx = client.transaction().await?;
    remove(&tx, &user.id).await?;
    history::note(&tx, &ctx, true, Entry::of("mfa_disabled", "account", &user)).await?;
    Events::emit(&tx, "auth.user.mfa_disabled", &json!({"user_id": user.id}), Some(&user.id), 0)
        .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok(Json(json!({"enabled": false})))
}

/// `POST /auth/v1/mfa/recovery-codes`: a new set. A recovery code cannot make new ones.
#[post("/auth/v1/mfa/recovery-codes")]
pub async fn new_recovery_codes(
    svc: Svc,
    ctx: Ctx,
    Body(sent): Body<Given>,
) -> Result<Json<Value>> {
    let mut client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    if sent.code.trim().replace(' ', "").len() != 6 {
        return Err(Error::invalid(
            "Use a code from your authenticator: a recovery code cannot make new ones.",
        )
        .code("invalid_code"));
    }
    prove(&svc, &ctx, &client, &user, &sent.code).await?;
    let tx = client.transaction().await?;
    let codes = fresh_codes(&tx, &user.id).await?;
    history::note(&tx, &ctx, true, Entry::of("recovery_codes_made", "account", &user)).await?;
    tx.commit().await?;
    Ok(Json(json!({"recovery_codes": codes})))
}
