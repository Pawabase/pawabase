//! Signing in to Studio. Admins are not people of the project: they have their own table, sign-in
//! and tokens.

use std::time::Duration;

use axum::{
    Json,
    http::{HeaderMap, StatusCode},
};
use kernel::{Admin, Error, Open, Result, app::audit};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::{
    admins::{FIRST, POLICY, TOKEN, any, claims, insert_first, open_session, wire},
    codes,
    service::{Body, Svc},
    users,
};

/// `GET /auth/v1/studio/state`: whether there is an admin yet.
pub async fn state(svc: Svc, _: Open) -> Result<Json<Value>> {
    Ok(Json(json!({"ready": any(&svc.app.db().await?).await?})))
}

/// The code from the log, and who the first admin is.
#[derive(Deserialize)]
pub struct First {
    code: String,
    email: String,
    password: String,
}

/// `POST /auth/v1/studio/first`: makes the first admin.
pub async fn make_first(svc: Svc, ctx: Open, Body(sent): Body<First>) -> Result<Json<Value>> {
    svc.slow(&ctx, "studio", 10)?;
    let email = users::email(&sent.email)?;
    POLICY.check(&sent.password, &email)?;
    codes::look(&svc.app.db().await?, FIRST, &sent.code).await?;
    let hash = svc.passwords.hash(&sent.password).await?;
    let mut client = svc.app.db().await?;
    let tx = client.transaction().await?;
    codes::take(&tx, FIRST, &sent.code).await?;
    let id = insert_first(&tx, &email, &hash)
        .await?
        .ok_or_else(|| Error::conflict("There is an admin already.").code("already_set_up"))?;
    audit(&tx, &ctx, "admin.created", &email, json!({"first": true})).await?;
    tx.commit().await?;
    drop(client);
    open_session(&svc, &ctx, &id, &hash).await.map(Json)
}

/// An admin's address and password.
#[derive(Deserialize)]
pub struct SignIn {
    email: String,
    password: String,
}

/// `POST /auth/v1/studio/token`: signs in. As with people, nothing tells whether the address is an
/// admin's.
pub async fn token(svc: Svc, ctx: Open, Body(sent): Body<SignIn>) -> Result<Json<Value>> {
    svc.slow(&ctx, "studio", 10)?;
    let email: String = sent
        .email
        .trim()
        .to_ascii_lowercase()
        .chars()
        .take(254)
        .collect();
    svc.most("studio", &email, 10, Duration::from_secs(900))
        .map_err(|e| Error {
            retry_after: e.retry_after,
            ..Error::too_many("Too many tries. Wait a while.", 60).code("locked_out")
        })?;
    let found = svc
        .app
        .db()
        .await?
        .query_opt(
            "SELECT id, password FROM auth.admins WHERE lower(email) = $1",
            &[&email],
        )
        .await?
        .map(|row| (row.get::<_, String>(0), row.get::<_, String>(1)));
    let good = svc
        .passwords
        .check(&sent.password, found.as_ref().map(|f| f.1.as_str()))
        .await?;
    let Some((id, hash)) = found.filter(|_| good) else {
        audit(
            &svc.app.db().await?,
            &ctx,
            "admin.sign_in_failed",
            &email,
            json!({}),
        )
        .await?;
        return Err(
            Error::invalid("The email or password is not right.").code("invalid_credentials")
        );
    };
    svc.forgive("studio", &email);
    open_session(&svc, &ctx, &id, &hash).await.map(Json)
}

/// `POST /auth/v1/studio/refresh`: a new token for a session that still goes on.
pub async fn refresh(svc: Svc, _: Admin, headers: HeaderMap) -> Result<Json<Value>> {
    let who = claims(&svc, &headers)?;
    let row = svc
        .app
        .db()
        .await?
        .query_opt(
            "SELECT a.id, a.email, a.name FROM auth.admin_sessions s \
                JOIN auth.admins a ON a.id = s.admin_id \
                WHERE s.id = $1 AND a.id = $2 AND s.expires_at > now()",
            &[&who.sid, &who.sub],
        )
        .await?
        .ok_or_else(|| {
            Error::unauthorized("This session has ended. Sign in again.").code("session_ended")
        })?;
    Ok(Json(wire(
        &svc,
        &who.sid,
        row.get(0),
        row.get(1),
        row.get(2),
    )))
}

/// `POST /auth/v1/studio/logout`: ends the session.
pub async fn log_out(svc: Svc, _: Admin, headers: HeaderMap) -> Result<StatusCode> {
    let who = claims(&svc, &headers)?;
    svc.app
        .db()
        .await?
        .execute("DELETE FROM auth.admin_sessions WHERE id = $1", &[&who.sid])
        .await?;
    svc.app.end_sessions(&[who.sid], TOKEN).await?;
    Ok(StatusCode::NO_CONTENT)
}
