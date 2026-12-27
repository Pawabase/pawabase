//! Someone's own passkeys: listing, adding and removing them.

use crate::engine::Json;
use crate::engine::{Ctx, Error, Result, events::Events};
use ax1s_auth::{NewPasskey, Secret};
use ax1s_db::{Record, Sql, sql};
use ax1s_http::{Status, delete, get, post};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::auth::{
    codes::{self, spent},
    history::{self, Entry},
    passkeys::{COLUMNS, MOST, owner, refused, site, view},
    service::{Body, Svc},
    users,
};

/// `GET /auth/v1/passkeys`: one's own passkeys.
#[get("/auth/v1/passkeys")]
pub async fn list(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let db = &svc.app.db;
    let user = svc.me(db, &ctx).await?;
    let rows = db
        .all::<Record>(Sql::numbered(
            format!("SELECT {COLUMNS} FROM auth.passkeys WHERE user_id = $1 ORDER BY created_at"),
            &[&user.id],
        ))
        .await?;
    Ok(Json(json!({"data": rows.iter().map(view).collect::<Vec<_>>()})))
}

/// `POST /auth/v1/passkeys/register/options`: what a device needs to make one.
#[post("/auth/v1/passkeys/register/options")]
pub async fn begin(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let (domain, _) = site(&svc, &settings)?;
    let db = &svc.app.db;
    let user = owner(&svc, &ctx, db).await?;
    let held: Vec<String> = db
        .values(sql!("SELECT credential_id FROM auth.passkeys WHERE user_id = {user.id}"))
        .await?;
    if held.len() as i64 >= MOST {
        return Err(Error::conflict(format!("An account has at most {MOST} passkeys."))
            .code("too_many_passkeys"));
    }
    let shown = user.email.as_deref().unwrap_or(&user.username);
    let challenge = Secret::random();
    let kind = |alg: i64| json!({"type": "public-key", "alg": alg});
    let held: Vec<Value> = held.iter().map(|id| json!({"type": "public-key", "id": id})).collect();
    let options = json!({
        "rp": {"id": domain, "name": settings.project_name},
        "user": {
            // the client sends this text's bytes to the device, which gives them back when
            // signing in
            "id": user.id,
            "name": shown,
            "displayName": if user.name.is_empty() { shown } else { &user.name },
        },
        "challenge": challenge,
        "pubKeyCredParams": [kind(-7), kind(-8), kind(-257)],
        "timeout": 300_000,
        "excludeCredentials": held,
        "authenticatorSelection": {
            "residentKey": "required",
            "requireResidentKey": true,
            "userVerification": "required",
        },
        "attestation": "none",
    });
    let state = json!({"challenge": challenge});
    let ticket = codes::issue(db, codes::PASSKEY_NEW, Some(&user.id), None, &state).await?;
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
#[post("/auth/v1/passkeys/register/verify")]
pub async fn add(svc: Svc, ctx: Ctx, Body(sent): Body<Made>) -> Result<(Status, Json<Value>)> {
    let settings = svc.settings().await?;
    let (_, site) = site(&svc, &settings)?;
    let name = users::name(sent.name.as_deref().unwrap_or("Passkey"))?;
    let db = &svc.app.db;
    let user = owner(&svc, &ctx, db).await?;
    let code = codes::take(db, codes::PASSKEY_NEW, &sent.ticket).await?;
    if code.user_id.as_ref() != Some(&user.id) {
        return Err(spent());
    }
    let given: NewPasskey = serde_json::from_value(sent.credential).map_err(|_| refused())?;
    let challenge = code.data["challenge"].as_str().unwrap_or_default();
    let passkey = site.made(&given, challenge).map_err(|_| refused())?;
    // a finger, a face or a PIN was asked for
    if !passkey.verified {
        return Err(refused());
    }
    let kept = json!({"key": passkey.key, "count": passkey.count});
    let tx = db.begin().await?;
    let row = tx
        .maybe::<Record>(Sql::numbered(
            format!(
                "INSERT INTO auth.passkeys (id, user_id, credential_id, credential, name, \
                    device_type, backed_up, transports) \
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8) \
                    ON CONFLICT (credential_id) DO NOTHING \
                    RETURNING {COLUMNS}"
            ),
            &[
                &crate::engine::id(),
                &user.id,
                &passkey.id,
                &kept,
                &if name.is_empty() { "Passkey" } else { &name },
                &if passkey.can_move { "multi_device" } else { "single_device" },
                &passkey.moved,
                &passkey.transports,
            ],
        ))
        .await?
        .ok_or_else(|| Error::conflict("That passkey is in use already.").code("passkey_exists"))?;
    history::note(&tx, &ctx, true, Entry::of("passkey_added", "account", &user)).await?;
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
    Ok((Status::CREATED, Json(json!({"passkey": view(&row)}))))
}

/// `DELETE /auth/v1/passkeys/{id}`: takes one away, unless it is the last way in.
#[delete("/auth/v1/passkeys/{id}")]
pub async fn remove(svc: Svc, ctx: Ctx, id: String) -> Result<Status> {
    let db = &svc.app.db;
    let user = owner(&svc, &ctx, db).await?;
    let tx = db.begin().await?;
    tx.one::<Record>(sql!("SELECT 1 FROM auth.users WHERE id = {user.id} FOR UPDATE")).await?;
    if tx.run(sql!("DELETE FROM auth.passkeys WHERE id = {id} AND user_id = {user.id}")).await? == 0
    {
        return Err(Error::not_found("There is no such passkey."));
    }
    users::has_way_in(&tx, &user.id).await?;
    history::note(&tx, &ctx, true, Entry::of("passkey_removed", "account", &user)).await?;
    tx.commit().await?;
    Ok(Status::NO_CONTENT)
}
