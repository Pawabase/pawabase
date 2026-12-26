//! `/logs/v1/…`: what Traffic, Logs and Analytics read, and the state of an error they can change.

use std::sync::Arc;

use axum::Json;
use axum::extract::{Path, Query, State};
use kernel::{Admin, App, Result};
use serde_json::Value;

use crate::client::Studio;
use crate::logs;
use crate::request::Asked;

/// Reads one of the pages of [`crate::logs`].
pub async fn log(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(path): Path<String>,
    Query(query): Query<Asked>,
) -> Result<Json<Value>> {
    Ok(Json(
        logs::read(&Studio { app, ctx: ctx.0 }, &path, &query).await?,
    ))
}
/// Marks an error as open, resolved or ignored.
pub async fn log_change(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(path): Path<String>,
    Json(body): Json<Value>,
) -> Result<Json<Value>> {
    Ok(Json(
        logs::change(&Studio { app, ctx: ctx.0 }, &path, &body).await?,
    ))
}
