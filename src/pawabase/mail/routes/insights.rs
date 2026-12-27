//! What became of the project's mail.

use std::sync::Arc;

use crate::engine::{Admin, App, Result};
use axum::{
    Json,
    extract::{Query, State},
};
use serde_json::Value;

use super::query::Asked;
use crate::mail::insights::report;

/// `GET /mail/v1/manage/mail/insights?minutes=`: a day unless said otherwise, from five minutes to
/// 90 days.
pub async fn insights(
    State(app): State<Arc<App>>,
    _: Admin,
    Query(query): Asked,
) -> Result<Json<Value>> {
    let minutes = query
        .get("minutes")
        .and_then(|minutes| minutes.parse::<i64>().ok())
        .unwrap_or(1440)
        .clamp(5, 90 * 1440);
    report(&app, minutes).await.map(Json)
}
