//! Who changed what in the project.

use ax1s_http::{Query, get};
use crate::engine::{Json};
use std::sync::Arc;

use crate::engine::{Admin, App, Result};
use serde_json::{Value, json};

use super::query::{Asked, number, word};
use crate::control::store::audit;

/// `GET /control/v1/audit?page&per_page&action&actor&q`
///
/// `action` is how the action starts: `key.` finds `key.created` and `key.revoked`.
#[get("/control/v1/audit")]
pub async fn list(app: Arc<App>, _: Admin, Query(query): Asked) -> Result<Json<Value>> {
    let page = number(&query, "page", 1, 100_000);
    let per_page = number(&query, "per_page", 25, 200);
    let (data, total) = audit::list(
        &app.db().await?,
        word(&query, "action"),
        word(&query, "actor"),
        word(&query, "q"),
        per_page,
        (page - 1) * per_page,
    )
    .await?;
    Ok(Json(json!({
        "data": data,
        "page": page,
        "per_page": per_page,
        "total": total,
    })))
}
