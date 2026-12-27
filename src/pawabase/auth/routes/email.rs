//! Asking for a mail, and what its link or code does.
//!
//! Asking for one is always answered the same way, and as fast, whether or not the address is
//! anyone's.

use ax1s_http::{post};
use crate::engine::{Json};
use crate::engine::{Ctx, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    codes,
    email::{by_link, changed, code_on, magic_on, new_password, owner, verified},
    mail::{not_too_many, on_its_way},
    service::{Body, Svc},
    users,
};

/// Where a mail should go. `create_user`: whether someone new gets an account.
#[derive(Deserialize)]
pub struct Ask {
    email: String,
    redirect_to: Option<String>,
    #[serde(default = "yes")]
    create_user: bool,
}

/// New people get an account unless said otherwise.
fn yes() -> bool {
    true
}

/// What all four have in common: the limits, the checks, and the queue.
pub async fn ask(svc: &Svc, ctx: &Ctx, sent: &Ask, what: &str) -> Result<Json<Value>> {
    svc.slow(ctx, "mail", 10)?;
    let settings = svc.settings().await?;
    let redirect = settings.redirect(sent.redirect_to.as_deref())?;
    let email = users::email(&sent.email)?;
    not_too_many(svc, &email)?;
    svc.queue_mail(
        &svc.app.db().await?,
        what,
        &email,
        json!({"redirect_to": redirect, "create": sent.create_user}),
    )
    .await?;
    Ok(Json(on_its_way()))
}

/// `POST /auth/v1/verify/request`: the mail to confirm an address with, again.
#[post("/auth/v1/verify/request")]
pub async fn ask_verify(svc: Svc, ctx: Ctx, Body(sent): Body<Ask>) -> Result<Json<Value>> {
    ask(&svc, &ctx, &sent, "verify").await
}

/// `POST /auth/v1/verify`: confirms an address, and signs in.
#[post("/auth/v1/verify")]
pub async fn verify(svc: Svc, ctx: Ctx, Body(sent): Body<Given>) -> Result<Json<Value>> {
    svc.slow(&ctx, "code", 30)?;
    verified(&svc, &ctx, &sent.token).await.map(Json)
}

/// `POST /auth/v1/recover`: a mail to choose a new password with.
#[post("/auth/v1/recover")]
pub async fn ask_recovery(svc: Svc, ctx: Ctx, Body(sent): Body<Ask>) -> Result<Json<Value>> {
    if !svc.settings().await?.methods.password {
        return Err(
            Error::forbidden("Signing in with a password is turned off.").code("password_disabled")
        );
    }
    ask(&svc, &ctx, &sent, "recovery").await
}

/// The token from the mail, and the new password.
#[derive(Deserialize)]
pub struct NewPassword {
    token: String,
    password: String,
}

/// `POST /auth/v1/recover/confirm`: sets the new password, and signs in.
#[post("/auth/v1/recover/confirm")]
pub async fn recover(svc: Svc, ctx: Ctx, Body(sent): Body<NewPassword>) -> Result<Json<Value>> {
    svc.slow(&ctx, "code", 30)?;
    new_password(&svc, &ctx, &sent.token, &sent.password).await.map(Json)
}

/// `POST /auth/v1/magic-link`: a mail with a link to sign in with.
#[post("/auth/v1/magic-link")]
pub async fn ask_magic(svc: Svc, ctx: Ctx, Body(sent): Body<Ask>) -> Result<Json<Value>> {
    magic_on(&svc).await?;
    ask(&svc, &ctx, &sent, "magic").await
}

/// `POST /auth/v1/magic-link/verify`: signs in with that link's token.
#[post("/auth/v1/magic-link/verify")]
pub async fn magic(svc: Svc, ctx: Ctx, Body(sent): Body<Given>) -> Result<Json<Value>> {
    svc.slow(&ctx, "code", 30)?;
    by_link(&svc, &ctx, &sent.token).await.map(Json)
}

/// `POST /auth/v1/email-code`: a mail with a code to sign in with.
#[post("/auth/v1/email-code")]
pub async fn ask_code(svc: Svc, ctx: Ctx, Body(sent): Body<Ask>) -> Result<Json<Value>> {
    code_on(&svc).await?;
    ask(&svc, &ctx, &sent, "email_code").await
}

/// The code, and the address it went to.
#[derive(Deserialize)]
pub struct Digits {
    email: String,
    code: String,
}

/// `POST /auth/v1/email-code/verify`: signs in with that code.
#[post("/auth/v1/email-code/verify")]
pub async fn code(svc: Svc, ctx: Ctx, Body(sent): Body<Digits>) -> Result<Json<Value>> {
    svc.slow(&ctx, "code", 30)?;
    code_on(&svc).await?;
    let email = users::email(&sent.email)?;
    let found = svc
        .take_digits(&svc.app.db().await?, codes::EMAIL_CODE, &email, &sent.code)
        .await?
        .ok_or_else(codes::wrong_code)?;
    owner(&svc, &ctx, found, "email_code").await.map(Json)
}

/// A token from a mail.
#[derive(Deserialize)]
pub struct Given {
    token: String,
}

/// `POST /auth/v1/email/confirm`: confirms a new address.
#[post("/auth/v1/email/confirm")]
pub async fn confirm_change(svc: Svc, ctx: Ctx, Body(sent): Body<Given>) -> Result<Json<Value>> {
    svc.slow(&ctx, "code", 30)?;
    changed(&svc, &ctx, &sent.token).await.map(Json)
}
