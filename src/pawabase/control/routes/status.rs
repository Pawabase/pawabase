//! Whether the server is up.

use ax1s_http::{get};
use crate::engine::{Json};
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

/// `GET /control/v1/status`: the program answers and so does the database.
#[get("/control/v1/status")]
pub async fn status(app: Arc<App>) -> Result<Json<Value>> {
    app.db().await?.simple_query("SELECT 1").await?;
    Ok(Json(json!({"status": "ok", "version": VERSION})))
}
