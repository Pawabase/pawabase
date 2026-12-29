//! Where people sign in from, for Studio.

use ax1s_http::{Status, delete, get};
use serde_json::{Value, json};

use crate::auth::{devices, service::Svc};
use crate::engine::{Admin, Json, Result, app::audit};

/// `GET /auth/v1/manage/devices`: the 500 that were seen last.
#[get("/auth/v1/manage/devices")]
pub async fn list_devices(svc: Svc, _: Admin) -> Result<Json<Value>> {
    let data = devices::list(&svc.app.db, "$1 = ''", "", 500, None).await?;
    Ok(Json(json!({"data": data})))
}

/// `GET /auth/v1/manage/users/{id}/devices`: one person's.
#[get("/auth/v1/manage/users/{id}/devices")]
pub async fn user_devices(svc: Svc, _: Admin, id: String) -> Result<Json<Value>> {
    let data = devices::list(&svc.app.db, "d.user_id = $1", &id, 200, None).await?;
    Ok(Json(json!({"data": data})))
}

/// `DELETE /auth/v1/manage/users/{id}/devices/{device}`: forgets one of them.
#[delete("/auth/v1/manage/users/{id}/devices/{device}")]
pub async fn forget_device(svc: Svc, ctx: Admin, id: String, device: String) -> Result<Status> {
    let db = &svc.app.db;
    devices::forget(db, &id, &device).await?;
    audit(db, &ctx, "user.device_forgotten", &id, json!({"device": device})).await?;
    Ok(Status::NO_CONTENT)
}
