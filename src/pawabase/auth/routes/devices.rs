//! The devices one signed in from.

use ax1s_http::{Status, delete, get};
use serde_json::{Value, json};

use crate::auth::{devices, service::Svc};
use crate::engine::{Ctx, Json, Result};

/// `GET /auth/v1/user/devices`: one's own, the last seen first.
#[get("/auth/v1/user/devices")]
pub async fn my_devices(svc: Svc, ctx: Ctx) -> Result<Json<Value>> {
    let db = &svc.app.db;
    let user = svc.me(db, &ctx).await?;
    let data = devices::list(db, "d.user_id = $1", &user.id, 200, Some(&ctx)).await?;
    Ok(Json(json!({"data": data})))
}

/// `DELETE /auth/v1/user/devices/{id}`: forgets one.
#[delete("/auth/v1/user/devices/{id}")]
pub async fn forget_device(svc: Svc, ctx: Ctx, id: String) -> Result<Status> {
    let db = &svc.app.db;
    let user = svc.me(db, &ctx).await?;
    devices::forget(db, &user.id, &id).await?;
    Ok(Status::NO_CONTENT)
}
