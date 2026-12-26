//! Someone's own passkeys: listing, adding and removing them.

use axum::{Json, extract::Path, http::StatusCode};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use kernel::{Ctx, Error, Result, events::Events};
use serde::Deserialize;
use serde_json::{Value, json};
use webauthn_rs::prelude::{PasskeyRegistration, RegisterPublicKeyCredential};

use crate::{
    codes::{self, spent},
    history::{self, Entry},
    passkeys::{COLUMNS, MOST, owner, refused, view, webauthn},
    service::{Body, Svc},
    users,
};

/// `GET /auth/v1/passkeys`: one's own passkeys.
pub async fn list(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    let rows = client
        .query(
            &format!("SELECT {COLUMNS} FROM auth.passkeys WHERE user_id = $1 ORDER BY created_at"),
            &[&user.id],
        )
        .await?;
    Ok(Json(
        json!({"data": rows.iter().map(view).collect::<Vec<_>>()}),
    ))
}

/// `POST /auth/v1/passkeys/register/options`: what a device needs to make one.
pub async fn begin(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let webauthn = webauthn(&svc, &settings)?;
    let client = svc.app.db().await?;
    let user = owner(&svc, &ctx, &client).await?;
    let held: Vec<String> = client
        .query(
            "SELECT credential_id FROM auth.passkeys WHERE user_id = $1",
            &[&user.id],
        )
        .await?
        .iter()
        .map(|r| r.get(0))
        .collect();
    if held.len() as i64 >= MOST {
        return Err(
            Error::conflict(format!("An account has at most {MOST} passkeys."))
                .code("too_many_passkeys"),
        );
    }
    let held = held
        .iter()
        .filter_map(|id| URL_SAFE_NO_PAD.decode(id).ok())
        .map(Into::into)
        .collect();
    let shown = user.email.as_deref().unwrap_or(&user.username);
    let (challenge, state) = webauthn
        .start_passkey_registration(
            uuid::Uuid::parse_str(&user.id).map_err(Error::internal)?,
            shown,
            if user.name.is_empty() {
                shown
            } else {
                &user.name
            },
            Some(held),
        )
        .map_err(Error::internal)?;
    let mut options = json!(challenge.public_key);
    // the client sends this text's bytes to the device, which gives them back when signing in
    options["user"]["id"] = json!(user.id);
    options["authenticatorSelection"]["residentKey"] = json!("required");
    options["authenticatorSelection"]["requireResidentKey"] = json!(true);
    let ticket = codes::issue(
        &client,
        codes::PASSKEY_NEW,
        Some(&user.id),
        None,
        &json!(state),
    )
    .await?;
    Ok(Json(json!({"ticket": ticket, "options": options})))
}

/// What the device made.
#[derive(Deserialize)]
pub struct Made {
    ticket: String,
    credential: Value,
    name: Option<String>,
}

/// `POST /auth/v1/passkeys/register/verify`: keeps it.
pub async fn add(svc: Svc, ctx: Ctx, Body(sent): Body<Made>) -> Result<(StatusCode, Json<Value>)> {
    let settings = svc.settings().await?;
    let webauthn = webauthn(&svc, &settings)?;
    let name = users::name(sent.name.as_deref().unwrap_or("Passkey"))?;
    let mut client = svc.app.db().await?;
    let user = owner(&svc, &ctx, &client).await?;
    let code = codes::take(&client, codes::PASSKEY_NEW, &sent.ticket).await?;
    if code.user_id.as_ref() != Some(&user.id) {
        return Err(spent());
    }
    let transports: Vec<String> = sent.credential["response"]["transports"]
        .as_array()
        .map(|all| {
            all.iter()
                .filter_map(Value::as_str)
                .filter(|t| t.len() < 20)
                .take(8)
                .map(str::to_owned)
                .collect()
        })
        .unwrap_or_default();
    let given: RegisterPublicKeyCredential =
        serde_json::from_value(sent.credential).map_err(|_| refused())?;
    let state: PasskeyRegistration = serde_json::from_value(code.data).map_err(Error::internal)?;
    let passkey = webauthn
        .finish_passkey_registration(&given, &state)
        .map_err(|_| refused())?;
    let kept = json!(passkey);
    let yes = |name: &str| kept["cred"][name] == json!(true);
    let tx = client.transaction().await?;
    let row = tx
        .query_opt(
            &format!(
                "INSERT INTO auth.passkeys (id, user_id, credential_id, credential, name, \
                    device_type, backed_up, transports) \
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8) \
                    ON CONFLICT (credential_id) DO NOTHING \
                    RETURNING {COLUMNS}"
            ),
            &[
                &kernel::id(),
                &user.id,
                &URL_SAFE_NO_PAD.encode(passkey.cred_id()),
                &kept,
                &if name.is_empty() { "Passkey" } else { &name },
                &if yes("backup_eligible") {
                    "multi_device"
                } else {
                    "single_device"
                },
                &yes("backup_state"),
                &transports,
            ],
        )
        .await?
        .ok_or_else(|| Error::conflict("That passkey is in use already.").code("passkey_exists"))?;
    history::note(
        &tx,
        &ctx,
        true,
        Entry::of("passkey_added", "account", &user),
    )
    .await?;
    Events::emit(
        &tx,
        "auth.user.updated",
        &json!({"user_id": user.id, "changed": ["passkeys"]}),
        Some(&user.id),
        0,
    )
    .await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok((StatusCode::CREATED, Json(json!({"passkey": view(&row)}))))
}

/// `DELETE /auth/v1/passkeys/{id}`: takes one away, unless it is the last way in.
pub async fn remove(svc: Svc, ctx: Ctx, Path(id): Path<String>) -> Result<StatusCode> {
    let mut client = svc.app.db().await?;
    let user = owner(&svc, &ctx, &client).await?;
    let tx = client.transaction().await?;
    tx.query_one(
        "SELECT 1 FROM auth.users WHERE id = $1 FOR UPDATE",
        &[&user.id],
    )
    .await?;
    if tx
        .execute(
            "DELETE FROM auth.passkeys WHERE id = $1 AND user_id = $2",
            &[&id, &user.id],
        )
        .await?
        == 0
    {
        return Err(Error::not_found("There is no such passkey."));
    }
    users::has_way_in(&tx, &user.id).await?;
    history::note(
        &tx,
        &ctx,
        true,
        Entry::of("passkey_removed", "account", &user),
    )
    .await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}
