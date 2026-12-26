//! Who may use Studio. Not people of the project: they have their own table, sign-in and tokens.

use std::{sync::Arc, time::Duration};
use anyhow::ensure;
use axum::{Json, Router, extract::{Path, Query}, http::{HeaderMap, StatusCode, header::AUTHORIZATION}, routing::{get, patch, post}};
use chrono::{DateTime, Utc};
use deadpool_postgres::GenericClient;
use kernel::{Admin, App, Ctx, Error, Open, Result, app::audit, crypto::{sha256, word}, keys::STUDIO};
use serde::Deserialize;
use serde_json::{Value, json};
use crate::{codes, config::PasswordPolicy, service::{Body, Svc, unprocessable}, users};

const TOKEN: i64 = 1800;
/// After this long an admin signs in again, however busy they are.
const SESSION_HOURS: i32 = 24 * 7;
const FIRST: &str = "first_admin";
const POLICY: PasswordPolicy = PasswordPolicy { min_length: 10, max_length: 1000, upper: false, lower: false, digit: false, symbol: false, min_unique: 0, no_common: true, no_personal: false };

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/auth/v1/studio/token", post(token)).route("/auth/v1/studio/refresh", post(refresh)).route("/auth/v1/studio/logout", post(log_out))
        .route("/auth/v1/studio/state", get(state)).route("/auth/v1/studio/first", post(make_first))
        .route("/auth/v1/manage/admins", get(list).post(add).delete(remove_named)).route("/auth/v1/manage/admins/{id}", patch(change).delete(remove))
}

/// A project without admins gets its first from the settings, or a code in the log that makes one.
pub async fn first(svc: &Svc) -> anyhow::Result<()> {
    let client = svc.app.db().await.map_err(|e| anyhow::anyhow!(e.message))?;
    if any(&client).await.map_err(|e| anyhow::anyhow!(e.message))? { return Ok(()); }
    if let (Some(email), Some(password)) = (&svc.app.settings.admin_email, &svc.app.settings.admin_password) {
        let email = users::email(email).map_err(|_| anyhow::anyhow!("ADMIN_EMAIL is not an email address"))?;
        ensure!(POLICY.check(password, &email).is_ok(), "ADMIN_PASSWORD needs at least {} characters, and not to be the address", POLICY.min_length);
        let hash = svc.passwords.hash(password).await.map_err(|e| anyhow::anyhow!(e.message))?;
        if insert_first(&client, &email, &hash).await.map_err(|e| anyhow::anyhow!(e.message))?.is_some() { tracing::info!("made the first Studio admin from ADMIN_EMAIL"); }
        return Ok(());
    }
    let code = word(18);
    client.execute("DELETE FROM auth.codes WHERE purpose = $1", &[&FIRST]).await?;
    client.execute("INSERT INTO auth.codes (id, purpose, hash, expires_at) VALUES ($1, $2, $3, now() + interval '7 days')", &[&kernel::id(), &FIRST, &sha256(&code)]).await?;
    tracing::warn!(code, "nobody can use Studio yet: open it and make the first admin with this code. It works once, for a week or until the next start");
    Ok(())
}
async fn any(client: &impl GenericClient) -> Result<bool> { Ok(client.query_one("SELECT EXISTS (SELECT 1 FROM auth.admins)", &[]).await?.get(0)) }
/// The first admin, if there is none: whoever comes second gets nothing.
async fn insert_first(client: &impl GenericClient, email: &str, hash: &str) -> Result<Option<String>> {
    let id = users::new_id();
    let made = client.execute("WITH one AS MATERIALIZED (SELECT pg_advisory_xact_lock(hashtext('auth first admin'))) INSERT INTO auth.admins (id, email, password) SELECT $1, $2, $3 FROM one WHERE NOT EXISTS (SELECT 1 FROM auth.admins)", &[&id, &email, &hash]).await?;
    Ok((made == 1).then_some(id))
}

async fn state(svc: Svc, _: Open) -> Result<Json<Value>> { Ok(Json(json!({"ready": any(&svc.app.db().await?).await?}))) }

#[derive(Deserialize)] struct First { code: String, email: String, password: String }
async fn make_first(svc: Svc, ctx: Open, Body(sent): Body<First>) -> Result<Json<Value>> {
    svc.slow(&ctx, "studio", 10)?;
    let email = users::email(&sent.email)?;
    POLICY.check(&sent.password, &email)?;
    codes::look(&svc.app.db().await?, FIRST, &sent.code).await?;
    let hash = svc.passwords.hash(&sent.password).await?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    codes::take(&tx, FIRST, &sent.code).await?;
    let id = insert_first(&tx, &email, &hash).await?.ok_or_else(|| Error::conflict("There is an admin already.").code("already_set_up"))?;
    audit(&tx, &ctx, "admin.created", &email, json!({"first": true})).await?;
    tx.commit().await?;
    drop(client);
    session(&svc, &ctx, &id, &hash).await.map(Json)
}

#[derive(Deserialize)] struct SignIn { email: String, password: String }
async fn token(svc: Svc, ctx: Open, Body(sent): Body<SignIn>) -> Result<Json<Value>> {
    svc.slow(&ctx, "studio", 10)?;
    let email: String = sent.email.trim().to_ascii_lowercase().chars().take(254).collect();
    svc.most("studio", &email, 10, Duration::from_secs(900)).map_err(|e| Error { retry_after: e.retry_after, ..Error::too_many("Too many tries. Wait a while.", 60).code("locked_out") })?;
    let found = svc.app.db().await?.query_opt("SELECT id, password FROM auth.admins WHERE lower(email) = $1", &[&email]).await?.map(|r| (r.get::<_, String>(0), r.get::<_, String>(1)));
    let good = svc.passwords.check(&sent.password, found.as_ref().map(|f| f.1.as_str())).await?;
    let Some((id, hash)) = found.filter(|_| good) else {
        audit(&svc.app.db().await?, &ctx, "admin.sign_in_failed", &email, json!({})).await?;
        return Err(Error::invalid("The email or password is not right.").code("invalid_credentials"));
    };
    svc.forgive("studio", &email);
    session(&svc, &ctx, &id, &hash).await.map(Json)
}
/// Starts a session for an admin whose password is still the one that was checked.
async fn session(svc: &Svc, ctx: &Ctx, id: &str, hash: &str) -> Result<Value> {
    let client = svc.app.db().await?;
    let sid = users::new_id();
    let row = client.query_opt("WITH a AS (UPDATE auth.admins SET last_sign_in_at = now() WHERE id = $2 AND password = $3 RETURNING id, email, name),
        made AS (INSERT INTO auth.admin_sessions (id, admin_id, ip, user_agent, expires_at) SELECT $1, id, $4, $5, now() + make_interval(hours => $6) FROM a) SELECT id, email, name FROM a",
        &[&sid, &id, &hash, &ctx.ip, &ctx.agent, &SESSION_HOURS]).await?.ok_or_else(|| Error::unauthorized("Sign in again."))?;
    audit(&client, ctx, "admin.signed_in", row.get(1), json!({})).await?;
    Ok(wire(svc, &sid, row.get(0), row.get(1), row.get(2)))
}
fn wire(svc: &Svc, sid: &str, id: &str, email: &str, name: &str) -> Value {
    let now = Utc::now().timestamp();
    let token = svc.app.keys().sign(&json!({"iss": svc.app.settings.public_url, "aud": STUDIO, "iat": now, "exp": now + TOKEN, "sub": id, "email": email, "sid": sid}));
    json!({"access_token": token, "token_type": "bearer", "expires_in": TOKEN, "admin": {"id": id, "email": email, "name": name}})
}
#[derive(Deserialize)] struct Claims { sub: String, sid: String }
/// Whose Studio token came with a request. A secret key is not someone.
fn claims(svc: &Svc, headers: &HeaderMap) -> Result<Claims> {
    let token = headers.get(AUTHORIZATION).and_then(|v| v.to_str().ok()).and_then(|v| v.split_once(' ')).map(|(_, t)| t.trim()).ok_or_else(|| Error::unauthorized("Sign in first."))?;
    svc.app.keys().check(token, STUDIO)
}
async fn refresh(svc: Svc, _: Admin, headers: HeaderMap) -> Result<Json<Value>> {
    let who = claims(&svc, &headers)?;
    let row = svc.app.db().await?.query_opt("SELECT a.id, a.email, a.name FROM auth.admin_sessions s JOIN auth.admins a ON a.id = s.admin_id WHERE s.id = $1 AND a.id = $2 AND s.expires_at > now()", &[&who.sid, &who.sub]).await?
        .ok_or_else(|| Error::unauthorized("This session has ended. Sign in again.").code("session_ended"))?;
    Ok(Json(wire(&svc, &who.sid, row.get(0), row.get(1), row.get(2))))
}
async fn log_out(svc: Svc, _: Admin, headers: HeaderMap) -> Result<StatusCode> {
    let who = claims(&svc, &headers)?;
    svc.app.db().await?.execute("DELETE FROM auth.admin_sessions WHERE id = $1", &[&who.sid]).await?;
    svc.app.end_sessions(&[who.sid], TOKEN).await?;
    Ok(StatusCode::NO_CONTENT)
}

async fn list(svc: Svc, _: Admin) -> Result<Json<Value>> {
    let rows = svc.app.db().await?.query("SELECT id, email, name, created_at, last_sign_in_at FROM auth.admins ORDER BY created_at, id LIMIT 200", &[]).await?;
    let data: Vec<Value> = rows.iter().map(|r| json!({"id": r.get::<_, String>(0), "email": r.get::<_, String>(1), "name": r.get::<_, String>(2), "created_at": r.get::<_, DateTime<Utc>>(3), "last_sign_in_at": r.get::<_, Option<DateTime<Utc>>>(4)})).collect();
    Ok(Json(json!({"page": 1, "per_page": 200, "total": data.len(), "data": data})))
}
#[derive(Deserialize)] struct New { email: String, password: String, #[serde(default)] name: String }
async fn add(svc: Svc, ctx: Admin, Body(sent): Body<New>) -> Result<(StatusCode, Json<Value>)> {
    let (email, name) = (users::email(&sent.email)?, users::name(&sent.name)?);
    POLICY.check(&sent.password, &email)?;
    let hash = svc.passwords.hash(&sent.password).await?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let row = tx.query_opt("INSERT INTO auth.admins (id, email, name, password) VALUES ($1, $2, $3, $4) ON CONFLICT (lower(email)) DO NOTHING RETURNING id, created_at", &[&users::new_id(), &email, &name, &hash]).await?.ok_or_else(|| Error::conflict("That address is an admin's already.").code("already_exists"))?;
    audit(&tx, &ctx, "admin.created", &email, json!({})).await?;
    tx.commit().await?;
    Ok((StatusCode::CREATED, Json(json!({"id": row.get::<_, String>(0), "email": email, "name": name, "created_at": row.get::<_, DateTime<Utc>>(1), "last_sign_in_at": null}))))
}
#[derive(Deserialize)] struct Change { password: Option<String>, name: Option<String> }
async fn change(svc: Svc, ctx: Admin, Path(id): Path<String>, Body(sent): Body<Change>) -> Result<StatusCode> {
    let name = sent.name.as_deref().map(users::name).transpose()?;
    if let Some(password) = &sent.password { POLICY.check(password, "")?; }
    let hash = match &sent.password { Some(password) => Some(svc.passwords.hash(password).await?), None => None };
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    let email: String = tx.query_opt("UPDATE auth.admins SET name = coalesce($2, name), password = coalesce($3, password) WHERE id = $1 RETURNING email", &[&id, &name, &hash]).await?.ok_or_else(nobody)?.get(0);
    let over = if hash.is_some() { end(&tx, &id).await? } else { vec![] };
    audit(&tx, &ctx, "admin.changed", &email, json!({"password": hash.is_some(), "name": name})).await?;
    tx.commit().await?;
    drop(client);
    svc.app.end_sessions(&over, TOKEN).await?;
    Ok(StatusCode::NO_CONTENT)
}
fn nobody() -> Error { Error::not_found("There is no such admin.") }
async fn end(client: &impl GenericClient, id: &str) -> Result<Vec<String>> { Ok(client.query("DELETE FROM auth.admin_sessions WHERE admin_id = $1 RETURNING id", &[&id]).await?.iter().map(|r| r.get(0)).collect()) }

#[derive(Deserialize)] struct Named { id: Option<String> }
async fn remove_named(svc: Svc, ctx: Admin, Query(sent): Query<Named>) -> Result<StatusCode> { remove(svc, ctx, Path(sent.id.ok_or_else(|| unprocessable("Say which admin: id."))?)).await }
async fn remove(svc: Svc, ctx: Admin, Path(id): Path<String>) -> Result<StatusCode> {
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    // all of them are held, so two admins cannot remove each other at once
    let all: Vec<String> = tx.query("SELECT id FROM auth.admins ORDER BY id FOR UPDATE", &[]).await?.iter().map(|r| r.get(0)).collect();
    if !all.contains(&id) { return Err(nobody()); }
    if all.len() == 1 { return Err(Error::conflict("This is the last admin: add another one first.").code("last_admin")); }
    let over = end(&tx, &id).await?;
    let email: String = tx.query_one("DELETE FROM auth.admins WHERE id = $1 RETURNING email", &[&id]).await?.get(0);
    audit(&tx, &ctx, "admin.removed", &email, json!({})).await?;
    tx.commit().await?;
    drop(client);
    svc.app.end_sessions(&over, TOKEN).await?;
    Ok(StatusCode::NO_CONTENT)
}
