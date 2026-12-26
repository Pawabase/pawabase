//! Signing up, in and out, and what someone does with their own account.

use std::{sync::Arc, time::Duration};
use axum::{Json, Router, extract::{Path, Query, State}, http::StatusCode, response::{IntoResponse, Response}, routing::{delete, get, post}};
use chrono::{DateTime, Utc};
use kernel::{App, Ctx, Error, Open, Result, events::Events};
use serde::Deserialize;
use serde_json::{Map, Value, json};
use crate::{codes, config, history::{self, Entry}, hooks, mail::{must_confirm, not_too_many}, service::{Body, Svc, sent, unprocessable}, sessions::{self, Proof}, users::{self, New, User}};

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/auth/v1/settings", get(settings)).route("/auth/v1/token-keys/jwks", get(jwks))
        .route("/auth/v1/signup", post(sign_up)).route("/auth/v1/token", post(token)).route("/auth/v1/logout", post(log_out))
        .route("/auth/v1/anonymous", post(anonymous)).route("/auth/v1/anonymous/upgrade", post(upgrade))
        .route("/auth/v1/user", get(me).patch(change_me))
        .route("/auth/v1/sessions", get(my_sessions)).route("/auth/v1/sessions/{id}", delete(end_session)).route("/auth/v1/history", get(my_history))
}

async fn settings(svc: Svc, _: Ctx) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let providers = config::providers(&svc.app.db().await?).await?;
    let policy = &settings.password_policy;
    Ok(Json(json!({
        "signup_enabled": settings.signup_enabled, "email_verification_required": must_confirm(&svc, &settings), "password_enabled": settings.methods.password, "magic_link_enabled": settings.methods.magic_link,
        "email_code_enabled": settings.methods.email_code, "anonymous_enabled": settings.methods.anonymous, "passkeys_enabled": settings.methods.passkeys, "mfa_enabled": settings.mfa.enabled, "providers": providers,
        "password_policy": {"kind": if policy.upper || policy.lower || policy.digit || policy.symbol { "strict" } else { "basic" }, "min_length": policy.min_length, "upper": policy.upper, "lower": policy.lower, "digit": policy.digit, "symbol": policy.symbol},
    })))
}
async fn jwks(State(app): State<Arc<App>>, _: Open) -> Response { ([("cache-control", "public, max-age=300")], Json(app.keys().jwks())).into_response() }

#[derive(Deserialize)]
struct SignUp { email: String, password: String, username: Option<String>, #[serde(default)] name: String, #[serde(default)] data: Map<String, Value>, redirect_to: Option<String> }
async fn sign_up(svc: Svc, ctx: Ctx, Body(sent): Body<SignUp>) -> Result<Response> {
    svc.slow(&ctx, "signup", 20)?;
    let settings = svc.settings().await?;
    if !settings.signup_enabled || !settings.methods.password { return Err(Error::forbidden("Signing up is turned off.").code("signup_disabled")); }
    let email = users::email(&sent.email)?;
    let redirect = settings.redirect(sent.redirect_to.as_deref())?;
    let (name, data) = (users::name(&sent.name)?, Value::Object(sent.data));
    users::metadata(&data)?;
    let username = sent.username.as_deref().filter(|u| !u.is_empty()).map(users::username).transpose()?;
    settings.email_refused(&email)?;
    settings.password_policy.check(&sent.password, &email)?;
    not_too_many(&svc, &email)?;
    hooks::before_signup(settings.hooks.before_signup.as_deref(), json!({"email": email, "name": name, "user_metadata": data, "method": "password", "ip": ctx.ip})).await?;
    if let Some(name) = &username && svc.app.db().await?.query_opt("SELECT 1 FROM auth.users WHERE lower(username) = $1", &[name]).await?.is_some() {
        return Err(Error::conflict("That username is taken.").code("username_taken").details(json!([{"field": "username", "message": "is taken"}])));
    }
    let hash = svc.passwords.hash(&sent.password).await?;
    if must_confirm(&svc, &settings) {
        // the account is made when the address is confirmed; until then the same is done and said whether or not there is one
        let (id, username) = (users::new_id(), username.unwrap_or_else(|| users::made_up_username(&email)));
        let mut client = svc.app.db().await?;
        let tx = client.transaction().await?;
        let waiting = codes::put(&tx, codes::SIGNUP, None, None, Some(&email), &json!({"id": id, "password": hash, "username": username, "name": name, "user_metadata": data})).await?;
        svc.queue_mail(&tx, "signup", &email, json!({"code": waiting, "redirect_to": redirect})).await?;
        tx.commit().await?;
        let user = json!({"id": id, "email": email, "username": username, "name": name, "avatar_url": null, "email_verified": false, "email_verified_at": null, "user_metadata": data, "app_metadata": {}, "roles": [],
            "mfa_enabled": false, "is_anonymous": false, "identities": [], "created_at": Utc::now(), "last_sign_in_at": null});
        return Ok((StatusCode::CREATED, Json(json!({"user": user, "session": null, "verification_required": true}))).into_response());
    }
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let user = users::create(&tx, &settings, New { email: Some(email.clone()), password_hash: Some(hash), username, name, user_metadata: data, method: "password".into(), ..Default::default() }, None).await?;
    if svc.mail.can_send() { svc.queue_mail(&tx, "verify", &email, json!({"redirect_to": redirect})).await?; }
    tx.commit().await?;
    drop(client);
    svc.app.events.wake();
    let mut answer = svc.sign_in(&ctx, &user, Proof { method: "password", aal: "aal1", org: None }).await?;
    answer["verification_required"] = json!(false);
    Ok((StatusCode::CREATED, Json(answer)).into_response())
}

#[derive(Deserialize)]
struct Token { grant_type: Option<String>, email: Option<String>, password: Option<String>, refresh_token: Option<String>, mfa_token: Option<String>, code: Option<String>, #[serde(default, deserialize_with = "sent")] org: Option<Option<String>> }
#[derive(Deserialize)] struct Grant { grant_type: Option<String> }
async fn token(svc: Svc, ctx: Ctx, Query(query): Query<Grant>, Body(sent): Body<Token>) -> Result<Json<Value>> {
    let grant = query.grant_type.or(sent.grant_type).unwrap_or_else(|| "password".into());
    let needed = |field: Option<String>, name: &str| field.filter(|f| !f.is_empty()).ok_or_else(|| Error::invalid(format!("{name} is needed.")));
    match grant.as_str() {
        "refresh_token" => {
            svc.slow(&ctx, "refresh", 120)?;
            let org = sent.org.as_ref().map(|o| o.as_deref());
            svc.refresh(&ctx, &needed(sent.refresh_token, "refresh_token")?, org).await.map(Json)
        }
        "mfa" => {
            svc.slow(&ctx, "signin", 30)?;
            crate::mfa::finish(&svc, &ctx, &needed(sent.mfa_token, "mfa_token")?, &needed(sent.code, "code")?, sent.org.flatten()).await.map(Json)
        }
        "password" => {
            svc.slow(&ctx, "signin", 30)?;
            let user = by_password(&svc, &ctx, &needed(sent.email, "email")?, &needed(sent.password, "password")?).await?;
            svc.sign_in(&ctx, &user, Proof { method: "password", aal: "aal1", org: sent.org.as_ref().and_then(|o| o.as_deref()) }).await.map(Json)
        }
        _ => Err(Error::invalid("grant_type is password, refresh_token or mfa.").code("unsupported_grant_type")),
    }
}
/// Whose email and password these are. Everything that can go wrong before the password was right looks the same and takes as long.
async fn by_password(svc: &Svc, ctx: &Ctx, email: &str, password: &str) -> Result<User> {
    let settings = svc.settings().await?;
    if !settings.methods.password { return Err(Error::forbidden("Signing in with a password is turned off.").code("password_disabled")); }
    let email = email.trim().to_ascii_lowercase();
    if let Err(error) = locked_out(svc, &settings, &email) { note_failure(svc, ctx, &email, None, "too many tries").await?; return Err(error); }
    let user = User::by_email(&svc.app.db().await?, &email).await?;
    let good = svc.passwords.check(password, user.as_ref().and_then(|u| u.password.as_deref())).await?;
    let user = match user {
        Some(user) if good => user,
        other => {
            note_failure(svc, ctx, &email, other.as_ref().map(|u| u.id.as_str()), "wrong email or password").await?;
            return Err(Error::invalid("The email or password is not right.").code("invalid_credentials"));
        }
    };
    svc.forgive("password", &email);
    // whoever is told this knew the password
    if let Err(error) = user.open() { note_failure(svc, ctx, &email, Some(&user.id), "blocked").await?; return Err(error); }
    if must_confirm(svc, &settings) && user.email_verified_at.is_none() { return Err(Error::forbidden("Confirm your email address first.").code("email_not_verified")); }
    Ok(user)
}
/// Counts a try at an account's password, whether or not there is such an account.
pub fn locked_out(svc: &Svc, settings: &config::Settings, email: &str) -> Result<()> {
    svc.most("password", email, settings.lockout.attempts, Duration::from_secs(settings.lockout.minutes * 60))
        .map_err(|e| Error { retry_after: e.retry_after, ..Error::too_many("Too many tries. Wait a while, or ask for a new password.", 60).code("locked_out") })
}
async fn note_failure(svc: &Svc, ctx: &Ctx, email: &str, user: Option<&str>, reason: &str) -> Result<()> {
    let email: String = email.chars().take(254).collect();
    history::note(&svc.app.db().await?, ctx, false, Entry { kind: "sign_in", method: "password", user, email: Some(&email), reason: Some(reason) }).await
}

#[derive(Deserialize)] struct LogOut { scope: Option<String> }
async fn log_out(svc: Svc, ctx: Ctx, Body(sent): Body<LogOut>) -> Result<Json<Value>> {
    let caller = ctx.user()?;
    let scope = sent.scope.as_deref().unwrap_or("local");
    let client = svc.app.db().await?;
    let over = match scope {
        "local" => sessions::end(&client, "user_id = $1 AND id = $2", &[&caller.id, &caller.session]).await?,
        "others" => sessions::end(&client, "user_id = $1 AND id <> $2", &[&caller.id, &caller.session]).await?,
        "global" => sessions::end_all(&client, &caller.id).await?,
        _ => return Err(unprocessable("scope is local, others or global.")),
    };
    history::note(&client, &ctx, true, Entry { kind: "sign_out", method: scope, user: Some(&caller.id), email: caller.email.as_deref(), reason: None }).await?;
    drop(client);
    svc.ended(over).await?;
    Ok(Json(json!({"signed_out": true, "scope": scope})))
}

async fn anonymous(svc: Svc, ctx: Ctx) -> Result<Response> {
    svc.slow(&ctx, "guest", 10)?;
    let settings = svc.settings().await?;
    if !settings.methods.anonymous { return Err(Error::forbidden("Guests are turned off.").code("anonymous_disabled")); }
    hooks::before_signup(settings.hooks.before_signup.as_deref(), json!({"email": null, "name": "", "user_metadata": {}, "method": "anonymous", "ip": ctx.ip})).await?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let user = users::create(&tx, &settings, New { anonymous: true, method: "anonymous".into(), ..Default::default() }, None).await?;
    tx.commit().await?;
    drop(client);
    svc.app.events.wake();
    Ok((StatusCode::CREATED, Json(svc.sign_in(&ctx, &user, Proof { method: "anonymous", aal: "aal1", org: None }).await?)).into_response())
}
#[derive(Deserialize)] struct Upgrade { email: String, password: Option<String>, name: Option<String>, redirect_to: Option<String> }
async fn upgrade(svc: Svc, ctx: Ctx, Body(sent): Body<Upgrade>) -> Result<Json<Value>> {
    svc.slow(&ctx, "signup", 20)?;
    let settings = svc.settings().await?;
    let user = svc.me(&svc.app.db().await?, &ctx).await?;
    if !user.anonymous { return Err(Error::conflict("This is a full account already.").code("not_anonymous")); }
    if !settings.signup_enabled { return Err(Error::forbidden("Signing up is turned off.").code("signup_disabled")); }
    let email = users::email(&sent.email)?;
    let redirect = settings.redirect(sent.redirect_to.as_deref())?;
    let name = sent.name.as_deref().map(users::name).transpose()?;
    settings.email_refused(&email)?;
    if let Some(password) = &sent.password { settings.password_policy.check(password, &email)?; }
    not_too_many(&svc, &email)?;
    hooks::before_signup(settings.hooks.before_signup.as_deref(), json!({"email": email, "name": name, "user_metadata": user.user_metadata, "method": "upgrade", "ip": ctx.ip})).await?;
    let hash = match &sent.password { Some(password) => Some(svc.passwords.hash(password).await?), None => None };
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    if must_confirm(&svc, &settings) {
        // they stay a guest until the address is confirmed
        let waiting = codes::put(&tx, codes::SIGNUP, None, Some(&user.id), Some(&email), &json!({"password": hash, "name": name})).await?;
        svc.queue_mail(&tx, "signup", &email, json!({"code": waiting, "redirect_to": redirect})).await?;
    } else {
        full_account(&tx, &settings, &user.id, &email, hash.as_deref(), name.as_deref(), false).await?;
        svc.queue_mail(&tx, "verify", &email, json!({"redirect_to": redirect})).await?;
    }
    tx.commit().await?;
    svc.app.events.wake();
    let user = User::by_id(&client, &user.id).await?.ok_or_else(|| Error::not_found("This account is gone."))?;
    Ok(Json(json!({"user": user.view(), "verification_sent": true})))
}
/// Makes a guest a full account, once.
pub async fn full_account(client: &impl deadpool_postgres::GenericClient, settings: &config::Settings, user: &str, email: &str, hash: Option<&str>, name: Option<&str>, verified: bool) -> Result<()> {
    let free = client.query_opt("SELECT 1 FROM auth.users WHERE lower(email) = $1", &[&email]).await?.is_none();
    let done = free && client.execute("UPDATE auth.users SET anonymous = false, email = $2, password = $3, password_changed_at = CASE WHEN $3::text IS NOT NULL THEN now() END, name = coalesce($4, name), email_verified_at = CASE WHEN $5 THEN now() END, updated_at = now() WHERE id = $1 AND anonymous",
        &[&user, &email, &hash, &name, &verified]).await.map_err(|e| if e.code().is_some_and(|c| c.code() == "23505") { users::taken() } else { e.into() })? == 1;
    if !done { return Err(users::taken()); }
    users::set_roles(client, user, &settings.default_roles).await?;
    Events::emit(client, "auth.user.upgraded", &json!({"user_id": user, "email": email}), Some(user), 0).await?;
    Ok(())
}

async fn me(svc: Svc, ctx: Ctx) -> Result<Json<Value>> { Ok(Json(own_view(&svc.me(&svc.app.db().await?, &ctx).await?, &ctx)?)) }
fn own_view(user: &User, ctx: &Ctx) -> Result<Value> {
    let (mut view, caller) = (user.view(), ctx.user()?);
    view["aal"] = json!(caller.aal);
    view["session_id"] = json!(caller.session);
    Ok(view)
}

#[derive(Deserialize)]
struct Change { name: Option<String>, avatar_url: Option<String>, username: Option<String>, data: Option<Value>, password: Option<String>, current_password: Option<String>, email: Option<String>, redirect_to: Option<String> }
async fn change_me(svc: Svc, ctx: Ctx, Body(sent): Body<Change>) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let user = svc.me(&svc.app.db().await?, &ctx).await?;
    let name = sent.name.as_deref().map(users::name).transpose()?;
    let avatar = sent.avatar_url.as_deref().map(users::avatar).transpose()?;
    let username = sent.username.as_deref().map(users::username).transpose()?;
    if let Some(data) = &sent.data { users::metadata(data)?; }
    let new_email = sent.email.as_deref().map(users::email).transpose()?.filter(|e| Some(e) != user.email.as_ref());
    let redirect = settings.redirect(sent.redirect_to.as_deref())?;
    if user.anonymous && (new_email.is_some() || sent.password.is_some()) { return Err(Error::conflict("A guest makes a full account first.").code("anonymous")); }
    if new_email.is_some() || sent.password.is_some() { svc.second_step(&ctx, &user)?; }
    if let Some(email) = &new_email { settings.email_refused(email)?; not_too_many(&svc, email)?; }
    let mut hash = None;
    if let Some(password) = &sent.password {
        settings.password_policy.check(password, user.email.as_deref().unwrap_or_default())?;
    }
    // either one takes the account over, so a token by itself is not enough
    if (sent.password.is_some() || new_email.is_some()) && user.password.is_some() {
        let about = user.email.as_deref().unwrap_or(&user.id);
        let current = sent.current_password.as_deref().filter(|p| !p.is_empty()).ok_or_else(|| Error::invalid("Send current_password too: a new email address or password needs it.").code("current_password_needed"))?;
        locked_out(&svc, &settings, about)?;
        if !svc.passwords.check(current, user.password.as_deref()).await? {
            let what = if sent.password.is_some() { "password_changed" } else { "email_changed" };
            history::note(&svc.app.db().await?, &ctx, false, Entry::of(what, "account", &user).because("wrong current password")).await?;
            return Err(Error::invalid("The current password is not right.").code("wrong_password"));
        }
        svc.forgive("password", about);
    }
    if let Some(password) = &sent.password { hash = Some(svc.passwords.hash(password).await?); }
    let mut changed = Vec::new();
    for (yes, what) in [(name.is_some(), "name"), (avatar.is_some(), "avatar_url"), (username.is_some(), "username"), (sent.data.is_some(), "user_metadata"), (hash.is_some(), "password"), (new_email.is_some(), "email (pending confirmation)")] { if yes { changed.push(what); } }
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    // the password must still be the one that was checked
    let done = tx.execute("UPDATE auth.users SET name = coalesce($2, name), avatar_url = CASE WHEN $3 THEN $4 ELSE avatar_url END, username = coalesce($5, username), user_metadata = user_metadata || coalesce($6::jsonb, '{}'),
        password = coalesce($7, password), password_changed_at = CASE WHEN $7::text IS NOT NULL THEN now() ELSE password_changed_at END, updated_at = now() WHERE id = $1 AND ($7::text IS NULL OR password IS NOT DISTINCT FROM $8)",
        &[&user.id, &name, &avatar.is_some(), &avatar.flatten(), &username, &sent.data, &hash, &user.password]).await
        .map_err(|e| if e.code().is_some_and(|c| c.code() == "23505") { Error::conflict("That username is taken.").code("username_taken") } else { e.into() })?;
    if done == 0 { return Err(Error::conflict("The account changed in the meantime. Try again.").code("try_again")); }
    let kept: i32 = tx.query_one("SELECT octet_length(user_metadata::text) FROM auth.users WHERE id = $1", &[&user.id]).await?.get(0);
    if kept > 64 << 10 { return Err(unprocessable("Profile data takes at most 64 KB.")); }
    let mut over = sessions::Ended::default();
    if hash.is_some() {
        over = sessions::end(&tx, "user_id = $1 AND id <> $2", &[&user.id, &ctx.user()?.session]).await?;
        history::note(&tx, &ctx, true, Entry::of("password_changed", "account", &user)).await?;
        if let Some(email) = &user.email { svc.queue_mail(&tx, "password_changed", email, json!({})).await?; }
    }
    if let Some(email) = &new_email { svc.queue_mail(&tx, "email_change", email, json!({"user_id": user.id, "redirect_to": redirect})).await?; }
    if !changed.is_empty() { Events::emit(&tx, "auth.user.updated", &json!({"user_id": user.id, "changed": changed}), Some(&user.id), 0).await?; }
    tx.commit().await?;
    drop(client);
    svc.ended(over).await?;
    svc.app.events.wake();
    let mut view = own_view(&svc.me(&svc.app.db().await?, &ctx).await?, &ctx)?;
    view["changed"] = json!(changed);
    Ok(Json(view))
}

async fn my_sessions(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    Ok(Json(json!({"data": sessions::list(&client, &user.id, Some(&ctx.user()?.session)).await?})))
}
async fn end_session(svc: Svc, ctx: Ctx, Path(id): Path<String>) -> Result<StatusCode> {
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    let over = sessions::end(&client, "user_id = $1 AND id = $2", &[&user.id, &id]).await?;
    if over.sessions.is_empty() { return Err(Error::not_found("There is no such session.")); }
    history::note(&client, &ctx, true, Entry::of("sign_out", "other", &user)).await?;
    drop(client);
    svc.ended(over).await?;
    Ok(StatusCode::NO_CONTENT)
}
async fn my_history(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    let rows = client.query("SELECT kind, method, success, reason, ip, user_agent, at FROM auth.history WHERE user_id = $1 ORDER BY id DESC LIMIT 50", &[&user.id]).await?;
    Ok(Json(json!({"data": rows.iter().map(|r| json!({"kind": r.get::<_, String>(0), "method": r.get::<_, String>(1), "success": r.get::<_, bool>(2), "reason": r.get::<_, Option<String>>(3), "ip": r.get::<_, Option<String>>(4),
        "user_agent": r.get::<_, Option<String>>(5), "at": r.get::<_, DateTime<Utc>>(6)})).collect::<Vec<_>>()})))
}
