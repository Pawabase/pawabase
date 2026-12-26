//! The project at a glance: how much there is of everything, and the last hour of requests.

use std::sync::Arc;

use axum::{Json, extract::State};
use kernel::{Admin, App, Result};
use serde_json::{Value, json};

use super::VERSION;
use crate::{http::origins::project, store};

/// `GET /control/v1/overview`
pub async fn overview(State(app): State<Arc<App>>, _: Admin) -> Result<Json<Value>> {
    let (files, bytes) = files::totals(&app).await?;
    let client = app.db().await?;
    let database = store::overview::database(&client).await?;
    let jobs = store::overview::jobs(&client).await?;
    let requests = store::overview::last_hour(&client).await?;
    Ok(Json(json!({
        "version": VERSION,
        "name": project(&app).await?.name,
        "database": {
            "bytes": database.bytes,
            "connections": database.connections,
            "tables": app.catalog().tables.len(),
        },
        "users": store::overview::rows_in(&client, "auth.users").await?,
        "functions": store::overview::rows_in(&client, "fn.functions").await?,
        "files": {"count": files, "bytes": bytes},
        "jobs": {
            "waiting": jobs.waiting,
            "running": jobs.running,
            "failed_today": jobs.failed_today,
        },
        "requests": requests,
    })))
}
