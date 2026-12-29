//! People's API keys, for Studio.

use ax1s_http::{Status, delete, get};
use serde_json::{Value, json};

use crate::auth::{keys, service::Svc};
use crate::engine::{Admin, Json, Result, app::audit};

/// `GET /auth/v1/manage/api-keys`: the 500 newest, with whose they are.
#[get("/auth/v1/manage/api-keys")]
pub async fn api_keys(svc: Svc, _: Admin) -> Result<Json<Value>> {
    let data = keys::list(&svc.app.db, "k.user_id IS NOT NULL AND $1 = ''", "", 500).await?;
    Ok(Json(json!({"data": data})))
}

/// `GET /auth/v1/manage/users/{id}/api-keys`: one person's.
#[get("/auth/v1/manage/users/{id}/api-keys")]
pub async fn user_keys(svc: Svc, _: Admin, id: String) -> Result<Json<Value>> {
    let data = keys::list(&svc.app.db, "k.user_id = $1", &id, 200).await?;
    Ok(Json(json!({"data": data})))
}

/// `DELETE /auth/v1/manage/api-keys/{id}`: takes one back.
#[delete("/auth/v1/manage/api-keys/{id}")]
pub async fn revoke_user_key(svc: Svc, ctx: Admin, id: String) -> Result<Status> {
    let db = &svc.app.db;
    keys::revoke(db, &id, "user_id IS NOT NULL AND $2 = ''", "").await?;
    audit(db, &ctx, "user.api_key_revoked", &id, json!({})).await?;
    svc.keys_changed().await?;
    Ok(Status::NO_CONTENT)
}
