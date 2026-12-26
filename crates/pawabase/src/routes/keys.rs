//! API keys: listing, making and revoking them.
//!
//! A key is shown whole once, when it is made. Only its hash is kept, so it cannot be shown again.

use std::sync::Arc;

use axum::{
    Json,
    extract::{Path, State},
    http::StatusCode,
};
use chrono::Utc;
use kernel::{
    Admin, App, Error, Result,
    app::{Changed, audit},
    keys::Keys,
};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::store::keys;

#[derive(Deserialize)]
pub struct NewKey {
    name: String,
    /// `publishable` for apps and websites, `secret` for the project's own servers.
    kind: String,
}

/// `GET /control/v1/keys`
pub async fn list(State(app): State<Arc<App>>, _: Admin) -> Result<Json<Value>> {
    let data = keys::list(&app.db().await?).await?;
    Ok(Json(json!({"data": data})))
}

/// `POST /control/v1/keys`: makes a key. This answer is the only one with the whole key in it.
pub async fn create(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Json(body): Json<NewKey>,
) -> Result<(StatusCode, Json<Value>)> {
    let name = body.name.trim();
    if name.is_empty() || name.chars().count() > 100 {
        return Err(Error::invalid("A key needs a name of up to 100 letters."));
    }
    if !matches!(body.kind.as_str(), "publishable" | "secret") {
        return Err(Error::invalid("A key is publishable or secret."));
    }
    let client = app.db().await?;
    let (id, key) = Keys::make(&client, name, &body.kind, ctx.actor()).await?;
    // Every server of the project reads its keys again, so the key works at once.
    app.changed(Changed::Keys).await?;
    audit(
        &client,
        &ctx,
        "key.created",
        name,
        json!({"kind": body.kind}),
    )
    .await?;
    let shown = keys::shown(&client, &id).await?;
    let made = json!({
        "id": id,
        "name": name,
        "kind": body.kind,
        "shown": shown,
        "key": key,
        "created_at": Utc::now(),
        "created_by": ctx.actor(),
    });
    Ok((StatusCode::CREATED, Json(made)))
}

/// `DELETE /control/v1/keys/{id}`: the key stops working at once. It stays in the table, so the
/// log can still say whose requests were whose.
pub async fn revoke(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(id): Path<String>,
) -> Result<StatusCode> {
    let client = app.db().await?;
    let name = keys::revoke(&client, &id)
        .await?
        .ok_or_else(|| Error::not_found("There is no such key."))?;
    app.changed(Changed::Keys).await?;
    audit(&client, &ctx, "key.revoked", &name, json!({})).await?;
    Ok(StatusCode::NO_CONTENT)
}
