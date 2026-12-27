//! The project at a glance: how much there is of everything, and the last hour of requests.

use crate::engine::Json;
use ax1s_http::get;
use std::sync::Arc;

use crate::engine::{Admin, App, Result};
use serde_json::{Value, json};

use super::VERSION;
use crate::{control::store, server::http::origins::project};

/// `GET /control/v1/overview`
#[get("/control/v1/overview")]
pub async fn overview(app: Arc<App>, _: Admin) -> Result<Json<Value>> {
    let (files, bytes) = crate::files::totals(&app).await?;
    let db = &app.db;
    let database = store::overview::database(db).await?;
    let jobs = store::overview::jobs(db).await?;
    let requests = store::overview::last_hour(db).await?;
    Ok(Json(json!({
        "version": VERSION,
        "name": project(&app).await?.name,
        "database": {
            "bytes": database.bytes,
            "connections": database.connections,
            "tables": app.catalog().tables.len(),
        },
        "users": store::overview::rows_in(db, "auth.users").await?,
        "functions": store::overview::rows_in(db, "fn.functions").await?,
        "files": {"count": files, "bytes": bytes},
        "jobs": {
            "waiting": jobs.waiting,
            "running": jobs.running,
            "failed_today": jobs.failed_today,
        },
        "requests": requests,
    })))
}
