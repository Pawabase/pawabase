//! `/logs/v1/…`: what Traffic, Logs and Analytics read, and the state of an error they can change.

use std::sync::Arc;

use crate::engine::{Admin, App, Result};
use axum::Json;
use axum::extract::{Path, Query, State};
use serde_json::Value;

use crate::studio::client::Studio;
use crate::studio::logs;
use crate::studio::request::Asked;

/// Reads one of the pages of [`crate::studio::logs`].
pub async fn log(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(path): Path<String>,
    Query(query): Query<Asked>,
) -> Result<Json<Value>> {
    Ok(Json(logs::read(&Studio { app, ctx: ctx.0 }, &path, &query).await?))
}
/// Marks an error as open, resolved or ignored.
pub async fn log_change(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(path): Path<String>,
    Json(body): Json<Value>,
) -> Result<Json<Value>> {
    Ok(Json(logs::change(&Studio { app, ctx: ctx.0 }, &path, &body).await?))
}
