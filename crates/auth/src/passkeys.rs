//! Passkeys. A device keeps the key and who it is for, so signing in asks for no address, and says nothing about who has an account.

use std::sync::Arc;
use axum::{Json, Router, extract::Path, http::StatusCode, routing::{delete, get, post}};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use chrono::{DateTime, Utc};
use kernel::{App, Ctx, Error, Result, events::Events};
use serde::Deserialize;
use serde_json::{Value, json};
use url::Url;
use webauthn_rs::prelude::{DiscoverableAuthentication, Passkey, PasskeyRegistration, PublicKeyCredential, RegisterPublicKeyCredential, Webauthn, WebauthnBuilder};
use crate::{codes::{self, spent}, config::Settings, history::{self, Entry}, service::{Body, Svc}, sessions::Proof, users::User};

const MOST: i64 = 20;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/auth/v1/passkeys", get(list)).route("/auth/v1/passkeys/{id}", delete(remove))
        .route("/auth/v1/passkeys/register/options", post(begin)).route("/auth/v1/passkeys/register/verify", post(add))
        .route("/auth/v1/passkeys/authenticate/options", post(ask)).route("/auth/v1/passkeys/authenticate/verify", post(sign_in))
}

/// Passkeys belong to a domain: only pages there, of addresses an admin named, may use them.
fn webauthn(svc: &Svc, settings: &Settings) -> Result<Webauthn> {
    if !settings.methods.passkeys { return Err(Error::forbidden("Passkeys are turned off.").code("passkeys_disabled")); }
    let unusable = || Error::conflict("Passkeys need the project's site address, or passkey_domain, in the settings.").code("passkeys_not_set_up");
    let known: Vec<Url> = [&settings.site_url, &svc.app.settings.public_url].into_iter().chain(&settings.redirect_urls).filter_map(|u| Url::parse(u).ok()).filter(|u| matches!(u.scheme(), "https" | "http")).collect();
    let domain = if settings.passkey_domain.is_empty() { known.first().and_then(Url::domain).ok_or_else(unusable)?.to_owned() } else { settings.passkey_domain.to_ascii_lowercase() };
    let mut origins = known.iter().filter(|u| u.domain().is_some_and(|host| host == domain || host.strip_suffix(&domain).is_some_and(|start| start.ends_with('.'))));
    let mut builder = WebauthnBuilder::new(&domain, origins.next().ok_or_else(unusable)?).map_err(|_| unusable())?.rp_name(&settings.project_name);
    for origin in origins { builder = builder.append_allowed_origin(origin); }
    builder.build().map_err(|_| unusable())
}
fn refused() -> Error { Error::invalid("That passkey could not be used.").code("invalid_passkey") }

async fn list(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let client = svc.app.db().await?;
    let user = svc.me(&client, &ctx).await?;
    let rows = client.query(&format!("SELECT {COLUMNS} FROM auth.passkeys WHERE user_id = $1 ORDER BY created_at"), &[&user.id]).await?;
    Ok(Json(json!({"data": rows.iter().map(view).collect::<Vec<_>>()})))
}
const COLUMNS: &str = "id, name, device_type, backed_up, transports, created_at, last_used_at";
fn view(r: &tokio_postgres::Row) -> Value {
    json!({"id": r.get::<_, String>(0), "name": r.get::<_, String>(1), "device_type": r.get::<_, String>(2), "backed_up": r.get::<_, bool>(3), "transports": r.get::<_, Vec<String>>(4), "created_at": r.get::<_, DateTime<Utc>>(5), "last_used_at": r.get::<_, Option<DateTime<Utc>>>(6)})
}

async fn begin(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let settings = svc.settings().await?;
    let webauthn = webauthn(&svc, &settings)?;
    let client = svc.app.db().await?;
    let user = owner(&svc, &ctx, &client).await?;
    let held: Vec<String> = client.query("SELECT credential_id FROM auth.passkeys WHERE user_id = $1", &[&user.id]).await?.iter().map(|r| r.get(0)).collect();
    if held.len() as i64 >= MOST { return Err(Error::conflict(format!("An account has at most {MOST} passkeys.")).code("too_many_passkeys")); }
    let held = held.iter().filter_map(|id| URL_SAFE_NO_PAD.decode(id).ok()).map(Into::into).collect();
    let shown = user.email.as_deref().unwrap_or(&user.username);
    let (challenge, state) = webauthn.start_passkey_registration(uuid::Uuid::parse_str(&user.id).map_err(Error::internal)?, shown, if user.name.is_empty() { shown } else { &user.name }, Some(held)).map_err(Error::internal)?;
    let mut options = json!(challenge.public_key);
    // the client sends this text's bytes to the device, which gives them back when signing in
    options["user"]["id"] = json!(user.id);
    options["authenticatorSelection"]["residentKey"] = json!("required");
    options["authenticatorSelection"]["requireResidentKey"] = json!(true);
    let ticket = codes::issue(&client, codes::PASSKEY_NEW, Some(&user.id), None, &json!(state)).await?;
    Ok(Json(json!({"ticket": ticket, "options": options})))
}
async fn owner(svc: &Svc, ctx: &Ctx, client: &deadpool_postgres::Object) -> Result<User> {
    let user = svc.me(client, ctx).await?;
    svc.second_step(ctx, &user)?;
    if user.anonymous { return Err(Error::conflict("A guest makes a full account first.").code("anonymous")); }
    Ok(user)
}

#[derive(Deserialize)] struct Made { ticket: String, credential: Value, name: Option<String> }
async fn add(svc: Svc, ctx: Ctx, Body(sent): Body<Made>) -> Result<(StatusCode, Json<Value>)> {
    let settings = svc.settings().await?;
    let webauthn = webauthn(&svc, &settings)?;
    let name = crate::users::name(sent.name.as_deref().unwrap_or("Passkey"))?;
    let mut client = svc.app.db().await?;
    let user = owner(&svc, &ctx, &client).await?;
    let code = codes::take(&client, codes::PASSKEY_NEW, &sent.ticket).await?;
    if code.user_id.as_ref() != Some(&user.id) { return Err(spent()); }
    let transports: Vec<String> = sent.credential["response"]["transports"].as_array().map(|all| all.iter().filter_map(Value::as_str).filter(|t| t.len() < 20).take(8).map(str::to_owned).collect()).unwrap_or_default();
    let given: RegisterPublicKeyCredential = serde_json::from_value(sent.credential).map_err(|_| refused())?;
    let state: PasskeyRegistration = serde_json::from_value(code.data).map_err(Error::internal)?;
    let passkey = webauthn.finish_passkey_registration(&given, &state).map_err(|_| refused())?;
    let kept = json!(passkey);
    let yes = |name: &str| kept["cred"][name] == json!(true);
    let tx = client.transaction().await?;
    let row = tx.query_opt(&format!("INSERT INTO auth.passkeys (id, user_id, credential_id, credential, name, device_type, backed_up, transports) VALUES ($1, $2, $3, $4, $5, $6, $7, $8) ON CONFLICT (credential_id) DO NOTHING RETURNING {COLUMNS}"),
        &[&kernel::id(), &user.id, &URL_SAFE_NO_PAD.encode(passkey.cred_id()), &kept, &if name.is_empty() { "Passkey" } else { &name }, &if yes("backup_eligible") { "multi_device" } else { "single_device" }, &yes("backup_state"), &transports]).await?
        .ok_or_else(|| Error::conflict("That passkey is in use already.").code("passkey_exists"))?;
    history::note(&tx, &ctx, true, Entry::of("passkey_added", "account", &user)).await?;
    Events::emit(&tx, "auth.user.updated", &json!({"user_id": user.id, "changed": ["passkeys"]}), Some(&user.id), 0).await?;
    tx.commit().await?;
    svc.app.events.wake();
    Ok((StatusCode::CREATED, Json(json!({"passkey": view(&row)}))))
}
async fn remove(svc: Svc, ctx: Ctx, Path(id): Path<String>) -> Result<StatusCode> {
    let mut client = svc.app.db().await?;
    let user = owner(&svc, &ctx, &client).await?;
    let tx = client.transaction().await?;
    tx.query_one("SELECT 1 FROM auth.users WHERE id = $1 FOR UPDATE", &[&user.id]).await?;
    if tx.execute("DELETE FROM auth.passkeys WHERE id = $1 AND user_id = $2", &[&id, &user.id]).await? == 0 { return Err(Error::not_found("There is no such passkey.")); }
    crate::users::has_way_in(&tx, &user.id).await?;
    history::note(&tx, &ctx, true, Entry::of("passkey_removed", "account", &user)).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

/// What a device needs to sign in. The same for everyone, so an address sent along changes nothing.
async fn ask(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    svc.slow(&ctx, "signin", 30)?;
    let settings = svc.settings().await?;
    let (challenge, state) = webauthn(&svc, &settings)?.start_discoverable_authentication().map_err(Error::internal)?;
    let ticket = codes::issue(&svc.app.db().await?, codes::PASSKEY_USE, None, None, &json!(state)).await?;
    Ok(Json(json!({"ticket": ticket, "options": challenge.public_key})))
}
#[derive(Deserialize)] struct Used { ticket: String, credential: Value }
async fn sign_in(svc: Svc, ctx: Ctx, Body(sent): Body<Used>) -> Result<Json<Value>> {
    svc.slow(&ctx, "signin", 30)?;
    let settings = svc.settings().await?;
    let webauthn = webauthn(&svc, &settings)?;
    let mut client = svc.app.db().await?;
    let code = codes::take(&client, codes::PASSKEY_USE, &sent.ticket).await?;
    let given: PublicKeyCredential = serde_json::from_value(sent.credential).map_err(|_| refused())?;
    let state: DiscoverableAuthentication = serde_json::from_value(code.data).map_err(Error::internal)?;
    let tx = client.transaction().await?;
    let row = tx.query_opt("SELECT id, user_id, credential FROM auth.passkeys WHERE credential_id = $1 FOR UPDATE", &[&URL_SAFE_NO_PAD.encode(given.get_credential_id())]).await?.ok_or_else(refused)?;
    let (id, user_id): (String, String) = (row.get(0), row.get(1));
    if given.get_user_unique_id().is_some_and(|handle| handle != user_id.as_bytes()) { return Err(refused()); }
    let mut passkey: Passkey = serde_json::from_value(row.get(2)).map_err(Error::internal)?;
    let result = webauthn.finish_discoverable_authentication_v2(&given, state, &passkey).map_err(|_| refused())?;
    if !result.user_verified() { return Err(refused()); }
    passkey.update_credential(&result);
    tx.execute("UPDATE auth.passkeys SET credential = $2, backed_up = $3, last_used_at = now() WHERE id = $1", &[&id, &json!(passkey), &result.backup_state()]).await?;
    tx.commit().await?;
    let user = User::by_id(&client, &user_id).await?.ok_or_else(refused)?;
    drop(client);
    // the device asked for a finger, a face or a PIN: having it and unlocking it are two steps
    svc.sign_in(&ctx, &user, Proof { method: "passkey", aal: "aal2", org: None }).await.map(Json)
}
