//! The audit log as a sheet, to keep or to hand to someone.

use std::sync::Arc;

use axum::extract::State;
use axum::http::header;
use axum::response::{IntoResponse, Response};
use kernel::{Admin, App, Result};
use serde_json::Value;

use crate::client::Studio;
use crate::project;

/// The audit log for a spreadsheet.
pub async fn audit_sheet(State(app): State<Arc<App>>, ctx: Admin) -> Result<Response> {
    // a cell that starts like a formula would be run as one
    let cell = |v: &Value| {
        let v = v.as_str().map_or_else(
            || {
                if v.is_null() {
                    String::new()
                } else {
                    v.to_string()
                }
            },
            str::to_owned,
        );
        let safe = if v.starts_with(['=', '+', '-', '@', '\t', '\r']) {
            format!("'{v}")
        } else {
            v
        };
        format!("\"{}\"", safe.replace('"', "\"\""))
    };
    let mut sheet = String::from("when,who,change,what,address,details\n");
    for row in project::audits(&Studio { app, ctx: ctx.0 }, 10_000).await? {
        sheet += &(["created_at", "actor", "action", "target", "ip", "details"]
            .map(|c| cell(&row[c]))
            .join(",")
            + "\n");
    }
    Ok((
        [
            (header::CONTENT_TYPE, "text/csv; charset=utf-8"),
            (
                header::CONTENT_DISPOSITION,
                "attachment; filename=\"audit.csv\"",
            ),
        ],
        sheet,
    )
        .into_response())
}
