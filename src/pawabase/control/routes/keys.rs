//! API keys: listing, making and revoking them.
//!
//! A key is shown whole once, when it is made. Only its hash is kept, so it cannot be shown again.

use crate::engine::Json;
use ax1s_http::{Status, delete, get, post};
use std::sync::Arc;

use crate::engine::{
    Admin, App, Error, Result,
    app::{Changed, audit},
    keys::Keys,
};
use chrono::Utc;
use serde::Deserialize;
use serde_json::{Value, json};

use crate::control::store::keys;

#[derive(Deserialize)]
pub struct NewKey {
    name: String,
    /// `publishable` for apps and websites, `secret` for the project's own servers.
    kind: String,
}

/// `GET /control/v1/keys`
#[get("/control/v1/keys")]
pub async fn list(app: Arc<App>, _: Admin) -> Result<Json<Value>> {
    let data = keys::list(&app.db).await?;
    Ok(Json(json!({"data": data})))
}

/// `POST /control/v1/keys`: makes a key. This answer is the only one with the whole key in it.
#[post("/control/v1/keys")]
pub async fn create(
    app: Arc<App>,
    ctx: Admin,
    Json(body): Json<NewKey>,
) -> Result<(Status, Json<Value>)> {
    let name = body.name.trim();
    if name.is_empty() || name.chars().count() > 100 {
        return Err(Error::invalid("A key needs a name of up to 100 letters."));
    }
    if !matches!(body.kind.as_str(), "publishable" | "secret") {
        return Err(Error::invalid("A key is publishable or secret."));
    }
    let db = &app.db;
    app.allowance.one_more("max_api_keys", keys::list(db).await?.len() as i64, "API keys")?;
    let (id, key) = Keys::make(db, name, &body.kind, ctx.actor()).await?;
    // Every server of the project reads its keys again, so the key works at once.
    app.changed(Changed::Keys).await?;
    audit(db, &ctx, "key.created", name, json!({"kind": body.kind})).await?;
    let shown = keys::shown(db, &id).await?;
    let made = json!({
        "id": id,
        "name": name,
        "kind": body.kind,
        "shown": shown,
        "key": key,
        "created_at": Utc::now(),
        "created_by": ctx.actor(),
    });
    Ok((Status::CREATED, Json(made)))
}

/// `DELETE /control/v1/keys/{id}`: the key stops working at once. It stays in the table, so the
/// log can still say whose requests were whose.
#[delete("/control/v1/keys/{id}")]
pub async fn revoke(app: Arc<App>, ctx: Admin, id: String) -> Result<Status> {
    let db = &app.db;
    let name =
        keys::revoke(db, &id).await?.ok_or_else(|| Error::not_found("There is no such key."))?;
    app.changed(Changed::Keys).await?;
    audit(db, &ctx, "key.revoked", &name, json!({})).await?;
    Ok(Status::NO_CONTENT)
}
