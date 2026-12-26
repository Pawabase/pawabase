//! What is done with a mail in between: confirming an address, a new password, links and codes to sign in with.
//! Asking for one is always answered the same way, and as fast, whether or not the address is anyone's.

use std::sync::Arc;
use axum::{Json, Router, routing::post};
use deadpool_postgres::GenericClient;
use kernel::{App, Ctx, Error, Result, events::Events};
use serde::Deserialize;
use serde_json::{Value, json};
use crate::{codes::{self, Code, spent}, hooks, history::{self, Entry}, mail::{not_too_many, on_its_way}, service::{Body, Svc}, sessions::{self, Proof}, signin::full_account, users::{self, New, User}};

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/auth/v1/verify/request", post(ask_verify)).route("/auth/v1/verify", post(verify)).route("/auth/v1/recover", post(ask_recovery)).route("/auth/v1/recover/confirm", post(recover))
        .route("/auth/v1/magic-link", post(ask_magic)).route("/auth/v1/magic-link/verify", post(magic)).route("/auth/v1/email-code", post(ask_code)).route("/auth/v1/email-code/verify", post(code))
        .route("/auth/v1/email/confirm", post(confirm_change))
}

#[derive(Deserialize)] struct Ask { email: String, redirect_to: Option<String>, #[serde(default = "yes")] create_user: bool }
fn yes() -> bool { true }
async fn ask(svc: &Svc, ctx: &Ctx, sent: &Ask, what: &str) -> Result<Json<Value>> {
    svc.slow(ctx, "mail", 10)?;
    let settings = svc.settings().await?;
    let redirect = settings.redirect(sent.redirect_to.as_deref())?;
    let email = users::email(&sent.email)?;
    not_too_many(svc, &email)?;
    svc.queue_mail(&svc.app.db().await?, what, &email, json!({"redirect_to": redirect, "create": sent.create_user})).await?;
    Ok(Json(on_its_way()))
}
async fn ask_verify(svc: Svc, ctx: Ctx, Body(sent): Body<Ask>) -> Result<Json<Value>> { ask(&svc, &ctx, &sent, "verify").await }
async fn ask_recovery(svc: Svc, ctx: Ctx, Body(sent): Body<Ask>) -> Result<Json<Value>> {
    if !svc.settings().await?.methods.password { return Err(Error::forbidden("Signing in with a password is turned off.").code("password_disabled")); }
    ask(&svc, &ctx, &sent, "recovery").await
}
async fn ask_magic(svc: Svc, ctx: Ctx, Body(sent): Body<Ask>) -> Result<Json<Value>> { magic_on(&svc).await?; ask(&svc, &ctx, &sent, "magic").await }
async fn ask_code(svc: Svc, ctx: Ctx, Body(sent): Body<Ask>) -> Result<Json<Value>> { code_on(&svc).await?; ask(&svc, &ctx, &sent, "email_code").await }
async fn magic_on(svc: &Svc) -> Result<()> { if svc.settings().await?.methods.magic_link { Ok(()) } else { Err(Error::forbidden("Sign-in links are turned off.").code("magic_link_disabled")) } }
async fn code_on(svc: &Svc) -> Result<()> { if svc.settings().await?.methods.email_code { Ok(()) } else { Err(Error::forbidden("Sign-in codes are turned off.").code("email_code_disabled")) } }

#[derive(Deserialize)] struct Given { token: String }
async fn verify(svc: Svc, ctx: Ctx, Body(sent): Body<Given>) -> Result<Json<Value>> { svc.slow(&ctx, "code", 30)?; verified(&svc, &ctx, &sent.token).await.map(Json) }
async fn magic(svc: Svc, ctx: Ctx, Body(sent): Body<Given>) -> Result<Json<Value>> { svc.slow(&ctx, "code", 30)?; by_link(&svc, &ctx, &sent.token).await.map(Json) }
async fn confirm_change(svc: Svc, ctx: Ctx, Body(sent): Body<Given>) -> Result<Json<Value>> { svc.slow(&ctx, "code", 30)?; changed(&svc, &ctx, &sent.token).await.map(Json) }
#[derive(Deserialize)] struct NewPassword { token: String, password: String }
async fn recover(svc: Svc, ctx: Ctx, Body(sent): Body<NewPassword>) -> Result<Json<Value>> { svc.slow(&ctx, "code", 30)?; new_password(&svc, &ctx, &sent.token, &sent.password).await.map(Json) }
#[derive(Deserialize)] struct Digits { email: String, code: String }
async fn code(svc: Svc, ctx: Ctx, Body(sent): Body<Digits>) -> Result<Json<Value>> {
    svc.slow(&ctx, "code", 30)?;
    code_on(&svc).await?;
    let email = users::email(&sent.email)?;
    let found = svc.take_digits(&svc.app.db().await?, codes::EMAIL_CODE, &email, &sent.code).await?.ok_or_else(codes::wrong_code)?;
    owner(&svc, &ctx, found, "email_code").await.map(Json)
}

/// The address of a sign-up, or of an account, is confirmed.
pub async fn verified(svc: &Svc, ctx: &Ctx, token: &str) -> Result<Value> {
    let settings = svc.settings().await?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let code = match codes::take(&tx, codes::SIGNUP, token).await { Ok(code) => Ok(code), Err(_) => codes::take(&tx, codes::VERIFY, token).await.map(|c| Code { data: Value::Null, ..c }) }?;
    let email = code.email.clone().ok_or_else(spent)?;
    let text = |name: &str| code.data.get(name).and_then(Value::as_str).map(str::to_owned);
    let user = match (&code.user_id, code.data.is_null()) {
        (Some(id), true) => {
            if tx.execute("UPDATE auth.users SET email_verified_at = coalesce(email_verified_at, now()), updated_at = now() WHERE id = $1 AND lower(email) = $2", &[id, &email]).await? == 0 { return Err(spent()); }
            Events::emit(&tx, "auth.user.verified", &json!({"user_id": id}), Some(id), 0).await?;
            id.clone()
        }
        (Some(guest), false) => { full_account(&tx, &settings, guest, &email, text("password").as_deref(), text("name").as_deref(), true).await.map_err(gone)?; guest.clone() }
        (None, _) => users::create(&tx, &settings, New { id: text("id"), email: Some(email), password_hash: text("password"), username: text("username"), name: text("name").unwrap_or_default(), user_metadata: code.data["user_metadata"].clone(), verified: true, method: "password".into(), ..Default::default() }, None).await.map_err(gone)?.id,
    };
    tx.commit().await?;
    let user = User::by_id(&client, &user).await?.ok_or_else(spent)?;
    drop(client);
    svc.app.events.wake();
    svc.sign_in_whole(ctx, &user, Proof { method: "email_verification", aal: "aal1", org: None }, "Your address is confirmed.").await
}
/// Someone else took the address in the meantime.
fn gone(error: Error) -> Error { if error.code == "email_taken" { spent() } else { error } }

pub async fn by_link(svc: &Svc, ctx: &Ctx, token: &str) -> Result<Value> {
    magic_on(svc).await?;
    let code = codes::take(&svc.app.db().await?, codes::MAGIC, token).await?;
    owner(svc, ctx, code, "magic_link").await
}
/// Signs in whoever an address belongs to, making an account when there is none.
async fn owner(svc: &Svc, ctx: &Ctx, code: Code, method: &str) -> Result<Value> {
    let settings = svc.settings().await?;
    let email = code.email.ok_or_else(spent)?;
    let known = User::by_email(&svc.app.db().await?, &email).await?;
    let user = match known {
        Some(user) => { user.open()?; if user.email_verified_at.is_some() { user } else { proved(svc, &user.id).await? } }
        None => {
            if code.data["create"] != json!(true) || !settings.signup_enabled { return Err(spent()); }
            hooks::before_signup(settings.hooks.before_signup.as_deref(), json!({"email": email, "name": "", "user_metadata": {}, "method": method, "ip": ctx.ip})).await?;
            let mut client = svc.app.db().await?;
            let tx = client.transaction().await?;
            let user = users::create(&tx, &settings, New { email: Some(email), verified: true, method: method.into(), ..Default::default() }, None).await.map_err(gone)?;
            tx.commit().await?;
            svc.app.events.wake();
            user
        }
    };
    svc.sign_in(ctx, &user, Proof { method, aal: "aal1", org: None }).await
}
/// Someone showed that an address nobody had confirmed is theirs: the account is theirs now, without what others left in it.
async fn proved(svc: &Svc, user: &str) -> Result<User> {
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let over = if users::claim(&tx, user).await? { sessions::end_all(&tx, user).await? } else { Default::default() };
    tx.commit().await?;
    let user = User::by_id(&client, user).await?.ok_or_else(spent)?;
    drop(client);
    svc.ended(over).await?;
    svc.app.events.wake();
    Ok(user)
}

/// A new password for whoever has the mail. Everyone who was signed in is not any more.
pub async fn new_password(svc: &Svc, ctx: &Ctx, token: &str, password: &str) -> Result<Value> {
    let settings = svc.settings().await?;
    // a password that is not good enough does not use the link up
    let email = codes::look(&svc.app.db().await?, codes::RECOVERY, token).await?.email.ok_or_else(spent)?;
    settings.password_policy.check(password, &email)?;
    let hash = svc.passwords.hash(password).await?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let id = codes::take(&tx, codes::RECOVERY, token).await?.user_id.ok_or_else(spent)?;
    users::claim(&tx, &id).await?;
    if tx.execute("UPDATE auth.users SET password = $2, password_changed_at = now(), updated_at = now() WHERE id = $1 AND lower(email) = $3 AND blocked_at IS NULL", &[&id, &hash, &email]).await? == 0 { return Err(spent()); }
    codes::void(&tx, &id, Some(&email)).await?;
    let over = sessions::end_all(&tx, &id).await?;
    let user = User::by_id(&tx, &id).await?.ok_or_else(spent)?;
    history::note(&tx, ctx, true, Entry::of("password_changed", "recovery", &user)).await?;
    Events::emit(&tx, "auth.user.updated", &json!({"user_id": id, "changed": ["password"]}), Some(&id), 0).await?;
    svc.queue_mail(&tx, "password_changed", &email, json!({})).await?;
    tx.commit().await?;
    drop(client);
    svc.ended(over).await?;
    svc.forgive("password", &email);
    svc.app.events.wake();
    svc.sign_in_whole(ctx, &user, Proof { method: "recovery", aal: "aal1", org: None }, "Your password was changed.").await
}
pub async fn changed(svc: &Svc, ctx: &Ctx, token: &str) -> Result<Value> {
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let code = codes::take(&tx, codes::EMAIL_CHANGE, token).await?;
    let (id, email) = (code.user_id.ok_or_else(spent)?, code.email.ok_or_else(spent)?);
    let user = User::by_id(&tx, &id).await?.ok_or_else(spent)?;
    user.open()?;
    tx.execute("UPDATE auth.users SET email = $2, email_verified_at = now(), updated_at = now() WHERE id = $1", &[&id, &email]).await.map_err(|e| if e.code().is_some_and(|c| c.code() == "23505") { spent() } else { e.into() })?;
    // what was sent to the old address does not open the account any more
    codes::void(&tx, &id, user.email.as_deref()).await?;
    history::note(&tx, ctx, true, Entry::of("email_changed", "account", &user)).await?;
    Events::emit(&tx, "auth.user.updated", &json!({"user_id": id, "changed": ["email"]}), Some(&id), 0).await?;
    if let Some(old) = &user.email { svc.queue_mail(&tx, "email_changed", old, json!({})).await?; }
    tx.commit().await?;
    svc.app.events.wake();
    Ok(json!({"email": email, "changed": true}))
}
/// Whether a recovery link still works, for the page it opens.
pub async fn can_recover(client: &impl GenericClient, token: &str) -> bool { codes::look(client, codes::RECOVERY, token).await.is_ok() }
