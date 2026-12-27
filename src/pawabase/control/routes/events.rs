//! What happened in the project, such as `orders.created`.

use ax1s_http::{Query, get};
use crate::engine::{Json};
use std::sync::Arc;

use crate::engine::{Admin, App, Result};
use serde_json::{Value, json};

use super::query::{Asked, number, word};
use crate::control::store::events::{self, Kind};

/// `GET /control/v1/events?limit&before&type`
///
/// `type` is `orders.*` for all of a kind, or the whole name of one.
#[get("/control/v1/events")]
pub async fn list(app: Arc<App>, _: Admin, Query(query): Asked) -> Result<Json<Value>> {
    let limit = number(&query, "limit", 50, 200);
    let before = word(&query, "before").and_then(|seq| seq.parse().ok());
    let kind = match word(&query, "type") {
        None => Kind::Any,
        Some(name) => match name.strip_suffix('*') {
            Some(start) => Kind::StartsWith(start),
            None => Kind::Is(name),
        },
    };
    let (data, next) = events::list(&app.db().await?, before, kind, limit).await?;
    Ok(Json(json!({"data": data, "next": next})))
}
