//! Whether the server is up.

use crate::engine::Json;
use ax1s_http::get;
use std::sync::Arc;

use crate::engine::{App, Result};
use serde_json::{Value, json};

use super::VERSION;

/// `GET /healthz`: the program answers. Asks nothing else, so a slow database does not get the
/// server restarted.
#[get("/healthz")]
pub async fn healthz() -> &'static str {
    "ok"
}

/// `GET /health`, and under the address of a part: the same for whoever asks this way.
///
/// Tables and functions have none: `/rest/v1/health` is the table `health`.
#[get("/health")]
pub async fn health() -> Json<Value> {
    up()
}

#[get("/health/v1")]
pub async fn project() -> Json<Value> {
    up()
}

#[get("/auth/v1/health")]
pub async fn auth() -> Json<Value> {
    up()
}

#[get("/storage/v1/health")]
pub async fn storage() -> Json<Value> {
    up()
}

#[get("/realtime/v1/health")]
pub async fn realtime() -> Json<Value> {
    up()
}

#[get("/mail/v1/health")]
pub async fn mail() -> Json<Value> {
    up()
}

fn up() -> Json<Value> {
    Json(json!({"status": "ok", "version": VERSION}))
}

/// `GET /control/v1/status`: the program answers and so does the database.
#[get("/control/v1/status")]
pub async fn status(app: Arc<App>) -> Result<Json<Value>> {
    app.db.check().await?;
    Ok(Json(json!({"status": "ok", "version": VERSION})))
}
