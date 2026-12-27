//! What Pawabase Cloud asks of a project it hosts, and tells it.

use crate::engine::Json;
use ax1s_http::{Query, Status, get, put};
use std::sync::Arc;

use super::query::{Asked, word};
use crate::control::store::usage;
use crate::engine::{
    Admin, App, Credential, Error, Result,
    allowance::{PLAN, Plan},
    app::Changed,
};
use serde_json::{Value, json};

/// Who Cloud says it is when it asks in its own name. People it lets into Studio go by their email
/// address, and only Cloud can sign either.
const CLOUD: &str = "cloud";

/// `GET /ops/v1/manage/plan-usage?month=`: what was used this month, and what the plan allows.
#[get("/ops/v1/manage/plan-usage")]
pub async fn show(app: Arc<App>, _: Admin, Query(query): Asked) -> Result<Json<Value>> {
    Ok(Json(usage::usage(&app, word(&query, "month")).await?))
}

/// `PUT /platform/v1/plan`: what the plan allows from now on. For Cloud alone: an owner may read
/// the plan, not change it.
#[put("/platform/v1/plan")]
pub async fn change(
    app: Arc<App>,
    ctx: Admin,
    Json(plan): Json<Plan>,
) -> Result<(Status, Json<Value>)> {
    if !matches!(&ctx.credential, Credential::Studio { id, .. } if id == CLOUD) {
        return Err(Error::forbidden("Only Pawabase Cloud sets the plan of a project."));
    }
    if *app.allowance.plan() != plan {
        app.set_setting(PLAN, &json!(plan)).await?;
        app.changed(Changed::Plan).await?;
    }
    Ok((Status::OK, Json(json!({"ok": true}))))
}
