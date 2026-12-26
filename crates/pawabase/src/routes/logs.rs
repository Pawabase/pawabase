//! The request log, newest first.

use std::sync::Arc;

use axum::{
    Json,
    extract::{Query, State},
};
use chrono::{DateTime, Utc};
use kernel::{Admin, App, Error, Result};
use serde_json::{Value, json};

use super::query::{Asked, number, word};
use crate::store::requests::{self, Wanted};

/// `GET /control/v1/logs?limit&before&since&status&level&service&method&q`
///
/// A page ends with `next`: the id to send as `before` for the page after it.
pub async fn list(
    State(app): State<Arc<App>>,
    _: Admin,
    Query(query): Asked,
) -> Result<Json<Value>> {
    let wanted = Wanted {
        before: word(&query, "before").and_then(|id| id.parse().ok()),
        since: word(&query, "since").map(time).transpose()?,
        status: word(&query, "status")
            .map(status)
            .transpose()?
            .unwrap_or((0, 999)),
        at_least: match word(&query, "level") {
            Some("error") => 500,
            Some("warning") => 400,
            _ => 0,
        },
        service: word(&query, "service"),
        method: word(&query, "method"),
        text: word(&query, "q"),
        limit: number(&query, "limit", 50, 200),
    };
    let data = requests::list(&app.db().await?, &wanted).await?;
    // Fewer than were asked for means there are no more.
    let next = if data.len() as i64 == wanted.limit {
        data.last().map(|line| line["id"].clone())
    } else {
        None
    };
    Ok(Json(json!({"data": data, "next": next})))
}

fn time(value: &str) -> Result<DateTime<Utc>> {
    value
        .parse()
        .map_err(|_| Error::invalid("since is a time, such as 2026-01-31T08:00:00Z."))
}

/// `404` is that status alone; `4xx` is everything from 400 to 499.
fn status(value: &str) -> Result<(i32, i32)> {
    let range = if value.len() == 3 && value.ends_with("xx") {
        value[..1]
            .parse::<i32>()
            .map(|first| (first * 100, first * 100 + 99))
    } else {
        value.parse().map(|status| (status, status))
    };
    range.map_err(|_| Error::invalid("status is a number, or 4xx."))
}
