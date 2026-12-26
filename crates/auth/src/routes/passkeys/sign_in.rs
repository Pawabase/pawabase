//! Signing in with a passkey.

use axum::Json;
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use kernel::{Ctx, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};
use webauthn_rs::prelude::{DiscoverableAuthentication, Passkey, PublicKeyCredential};

use crate::{
    codes,
    passkeys::{refused, webauthn},
    service::{Body, Svc},
    sessions::Proof,
    users::User,
};

/// `POST /auth/v1/passkeys/authenticate/options`: what a device needs to sign in. The same for
/// everyone, so an address sent along changes nothing.
pub async fn ask(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    svc.slow(&ctx, "signin", 30)?;
    let settings = svc.settings().await?;
    let (challenge, state) = webauthn(&svc, &settings)?
        .start_discoverable_authentication()
        .map_err(Error::internal)?;
    let ticket = codes::issue(
        &svc.app.db().await?,
        codes::PASSKEY_USE,
        None,
        None,
        &json!(state),
    )
    .await?;
    Ok(Json(
        json!({"ticket": ticket, "options": challenge.public_key}),
    ))
}

/// What the device answered.
#[derive(Deserialize)]
pub struct Used {
    ticket: String,
    credential: Value,
}

/// `POST /auth/v1/passkeys/authenticate/verify`: signs in with it. It counts as two steps: having
/// the device, and unlocking it.
pub async fn sign_in(svc: Svc, ctx: Ctx, Body(sent): Body<Used>) -> Result<Json<Value>> {
    svc.slow(&ctx, "signin", 30)?;
    let settings = svc.settings().await?;
    let webauthn = webauthn(&svc, &settings)?;
    let mut client = svc.app.db().await?;
    let code = codes::take(&client, codes::PASSKEY_USE, &sent.ticket).await?;
    let given: PublicKeyCredential =
        serde_json::from_value(sent.credential).map_err(|_| refused())?;
    let state: DiscoverableAuthentication =
        serde_json::from_value(code.data).map_err(Error::internal)?;
    let tx = client.transaction().await?;
    let row = tx
        .query_opt(
            "SELECT id, user_id, credential \
                FROM auth.passkeys WHERE credential_id = $1 FOR UPDATE",
            &[&URL_SAFE_NO_PAD.encode(given.get_credential_id())],
        )
        .await?
        .ok_or_else(refused)?;
    let (id, user_id): (String, String) = (row.get(0), row.get(1));
    if given
        .get_user_unique_id()
        .is_some_and(|handle| handle != user_id.as_bytes())
    {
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
    tx.execute(
        "UPDATE auth.passkeys SET credential = $2, backed_up = $3, \
            last_used_at = now() WHERE id = $1",
        &[&id, &json!(passkey), &result.backup_state()],
    )
    .await?;
    tx.commit().await?;
    let user = User::by_id(&client, &user_id).await?.ok_or_else(refused)?;
    drop(client);
    // the device asked for a finger, a face or a PIN: having it and unlocking it are two steps
    svc.sign_in(
        &ctx,
        &user,
        Proof {
            method: "passkey",
            aal: "aal2",
            org: None,
        },
    )
    .await
    .map(Json)
}
