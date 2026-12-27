//! Signing in with a passkey.

use crate::engine::Json;
use crate::engine::{Ctx, Error, Result};
use ax1s_auth::{PasskeyAnswer, Secret};
use ax1s_db::{Record, sql};
use ax1s_http::post;
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    codes,
    passkeys::{refused, site},
    service::{Body, Svc},
    sessions::Proof,
    users::User,
};

/// `POST /auth/v1/passkeys/authenticate/options`: what a device needs to sign in. The same for
/// everyone, so an address sent along changes nothing.
#[post("/auth/v1/passkeys/authenticate/options")]
pub async fn ask(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    svc.slow(&ctx, "signin", 30)?;
    let settings = svc.settings().await?;
    let (domain, _) = site(&svc, &settings)?;
    let challenge = Secret::random();
    let state = json!({"challenge": challenge});
    let ticket = codes::issue(&svc.app.db, codes::PASSKEY_USE, None, None, &state).await?;
    let options = json!({
        "challenge": challenge,
        "timeout": 300_000,
        "rpId": domain,
        "allowCredentials": [],
        "userVerification": "required",
    });
    Ok(Json(json!({"ticket": ticket, "options": options})))
}

/// What the device answered.
#[derive(Deserialize)]
pub struct Used {
    ticket: String,
    credential: Value,
}

/// `POST /auth/v1/passkeys/authenticate/verify`: signs in with it. It counts as two steps: having
/// the device, and unlocking it.
#[post("/auth/v1/passkeys/authenticate/verify")]
pub async fn sign_in(svc: Svc, ctx: Ctx, Body(sent): Body<Used>) -> Result<Json<Value>> {
    svc.slow(&ctx, "signin", 30)?;
    let settings = svc.settings().await?;
    let (_, site) = site(&svc, &settings)?;
    let db = &svc.app.db;
    let code = codes::take(db, codes::PASSKEY_USE, &sent.ticket).await?;
    let given: PasskeyAnswer = serde_json::from_value(sent.credential).map_err(|_| refused())?;
    let tx = db.begin().await?;
    let row = tx
        .maybe::<Record>(sql!(
            "SELECT id, user_id, credential \
                FROM auth.passkeys WHERE credential_id = {given.id()} FOR UPDATE"
        ))
        .await?
        .ok_or_else(refused)?;
    let (id, user_id): (String, String) = (row.get(0), row.get(1));
    if given.user().is_some_and(|user| user != user_id.as_bytes()) {
        return Err(refused());
    }
    let mut kept: Value = row.get(2);
    let (key, count) = (kept["key"].as_str().unwrap_or_default(), kept["count"].as_u64());
    let challenge = code.data["challenge"].as_str().unwrap_or_default();
    let used =
        site.used(&given, challenge, key, count.unwrap_or(0) as u32).map_err(|_| refused())?;
    if !used.verified {
        return Err(refused());
    }
    kept["count"] = json!(used.count);
    tx.run(sql!(
        "UPDATE auth.passkeys SET credential = {kept}, backed_up = {used.moved}, \
            last_used_at = now() WHERE id = {id}"
    ))
    .await?;
    tx.commit().await?;
    let user = User::by_id(db, &user_id).await?.ok_or_else(refused)?;
    // the device asked for a finger, a face or a PIN: having it and unlocking it are two steps
    svc.sign_in(&ctx, &user, Proof { method: "passkey", aal: "aal2", org: None }).await.map(Json)
}
