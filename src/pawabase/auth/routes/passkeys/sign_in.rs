//! Signing in with a passkey.

use crate::engine::Json;
use crate::engine::{Ctx, Error, Result};
use ax1s_db::{Record, sql};
use ax1s_http::post;
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use serde::Deserialize;
use serde_json::{Value, json};
use webauthn_rs::prelude::{DiscoverableAuthentication, Passkey, PublicKeyCredential};

use crate::auth::{
    codes,
    passkeys::{refused, webauthn},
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
    let (challenge, state) =
        webauthn(&svc, &settings)?.start_discoverable_authentication().map_err(Error::internal)?;
    let ticket = codes::issue(&svc.app.db, codes::PASSKEY_USE, None, None, &json!(state)).await?;
    Ok(Json(json!({"ticket": ticket, "options": challenge.public_key})))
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
    let webauthn = webauthn(&svc, &settings)?;
    let db = &svc.app.db;
    let code = codes::take(db, codes::PASSKEY_USE, &sent.ticket).await?;
    let given: PublicKeyCredential =
        serde_json::from_value(sent.credential).map_err(|_| refused())?;
    let state: DiscoverableAuthentication =
        serde_json::from_value(code.data).map_err(Error::internal)?;
    let tx = db.begin().await?;
    let row = tx
        .maybe::<Record>(sql!("SELECT id, user_id, credential \
                FROM auth.passkeys WHERE credential_id = {URL_SAFE_NO_PAD.encode(given.get_credential_id())} FOR UPDATE"))
        .await?
        .ok_or_else(refused)?;
    let (id, user_id): (String, String) = (row.get(0), row.get(1));
    if given.get_user_unique_id().is_some_and(|handle| handle != user_id.as_bytes()) {
        return Err(refused());
    }
    let mut passkey: Passkey = serde_json::from_value(row.get(2)).map_err(Error::internal)?;
    let result = webauthn
        .finish_discoverable_authentication_v2(&given, state, &passkey)
        .map_err(|_| refused())?;
    if !result.user_verified() {
        return Err(refused());
    }
    passkey.update_credential(&result);
    tx.run(sql!("UPDATE auth.passkeys SET credential = {json!(passkey)}, backed_up = {result.backup_state()}, \
            last_used_at = now() WHERE id = {id}"))
    .await?;
    tx.commit().await?;
    let user = User::by_id(db, &user_id).await?.ok_or_else(refused)?;
    drop(db);
    // the device asked for a finger, a face or a PIN: having it and unlocking it are two steps
    svc.sign_in(&ctx, &user, Proof { method: "passkey", aal: "aal2", org: None }).await.map(Json)
}
