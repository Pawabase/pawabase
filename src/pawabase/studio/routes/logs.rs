//! `/logs/v1/…`: what Traffic, Logs and Analytics read, and the state of an error they can change.

use crate::engine::Json;
use ax1s_http::{Query, get, patch};
use std::sync::Arc;

use crate::engine::{Admin, App, Result};
use serde_json::Value;

use crate::studio::client::Studio;
use crate::studio::logs;
use crate::studio::request::Asked;

/// Reads one of the pages of [`crate::studio::logs`].
#[get("/logs/v1/{*path}")]
pub async fn log(
    app: Arc<App>,
    ctx: Admin,
    path: String,
    Query(query): Query<Asked>,
) -> Result<Json<Value>> {
    Ok(Json(logs::read(&Studio { app, ctx: ctx.0 }, &path, &query).await?))
}
/// Marks an error as open, resolved or ignored.
#[patch("/logs/v1/{*path}")]
pub async fn log_change(
    app: Arc<App>,
    ctx: Admin,
    path: String,
    Json(body): Json<Value>,
) -> Result<Json<Value>> {
    Ok(Json(logs::change(&Studio { app, ctx: ctx.0 }, &path, &body).await?))
}
