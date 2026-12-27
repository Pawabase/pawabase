//! An admin's sessions and tokens. They are for Studio only: apps refuse them.

use crate::engine::{Ctx, Error, Result, app::audit, keys::STUDIO};
use ax1s_db::{Executor, Record, sql};
use ax1s_http::HeaderMap;
use ax1s_http::header::AUTHORIZATION;
use chrono::Utc;
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{service::Svc, users};

/// How many seconds a token works. Studio asks for a new one before that.
pub const TOKEN: i64 = 1800;

/// After this long an admin signs in again, however busy they are.
const SESSION_HOURS: i32 = 24 * 7;

/// Starts a session for an admin whose password is still the one that was checked.
pub async fn open_session(svc: &Svc, ctx: &Ctx, id: &str, hash: &str) -> Result<Value> {
    let db = &svc.app.db;
    let sid = users::new_id();
    let row = db
        .maybe::<Record>(sql!(
            "WITH a AS (UPDATE auth.admins SET last_sign_in_at = now() WHERE id = {id} AND \
                password = {hash} RETURNING id, email, name), made AS (INSERT INTO \
                auth.admin_sessions (id, admin_id, ip, user_agent, expires_at) SELECT {sid}, id, \
                {ctx.ip}, {ctx.agent}, now() + make_interval(hours => {SESSION_HOURS}) FROM a) \
                SELECT id, email, name FROM a"
        ))
        .await?
        .ok_or_else(|| Error::unauthorized("Sign in again."))?;
    audit(db, ctx, "admin.signed_in", &row.get::<_, String>(1), json!({})).await?;
    Ok(wire(
        svc,
        &sid,
        &row.get::<_, String>(0),
        &row.get::<_, String>(1),
        &row.get::<_, String>(2),
    ))
}

/// What Studio gets after signing in or refreshing.
pub fn wire(svc: &Svc, sid: &str, id: &str, email: &str, name: &str) -> Value {
    let now = Utc::now().timestamp();
    let token = svc.app.keys().sign(&json!({
        "iss": svc.app.settings.public_url,
        "aud": STUDIO,
        "iat": now,
        "exp": now + TOKEN,
        "sub": id,
        "email": email,
        "sid": sid,
    }));
    json!({
        "access_token": token,
        "token_type": "bearer",
        "expires_in": TOKEN,
        "admin": {"id": id, "email": email, "name": name},
    })
}

/// What we need of a token: whose it is, and which session.
#[derive(Deserialize)]
pub struct Claims {
    pub sub: String,
    pub sid: String,
}

/// Whose Studio token came with a request. A secret key is not someone.
pub fn claims(svc: &Svc, headers: &HeaderMap) -> Result<Claims> {
    let token = headers
        .get(AUTHORIZATION)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.split_once(' '))
        .map(|(_, t)| t.trim())
        .ok_or_else(|| Error::unauthorized("Sign in first."))?;
    svc.app.keys().check(token, STUDIO)
}

/// Ends all of an admin's sessions. Gives back which, so their tokens can be refused.
pub async fn end(db: &dyn Executor, id: &str) -> Result<Vec<String>> {
    Ok(db
        .values(sql!("DELETE FROM auth.admin_sessions WHERE admin_id = {id} RETURNING id"))
        .await?)
}
