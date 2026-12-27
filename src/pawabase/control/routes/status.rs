//! Whether the server is up.

use std::sync::Arc;

use crate::engine::{App, Result};
use axum::{Json, extract::State};
use serde_json::{Value, json};

use super::VERSION;

/// `GET /healthz`: the program answers. Asks nothing else, so a slow database does not get the
/// server restarted.
pub async fn healthz() -> &'static str {
    "ok"
}

/// `GET /control/v1/status`: the program answers and so does the database.
pub async fn status(State(app): State<Arc<App>>) -> Result<Json<Value>> {
    app.db().await?.simple_query("SELECT 1").await?;
    Ok(Json(json!({"status": "ok", "version": VERSION})))
}
