//! One request, and everything that was written down while it ran.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::logs::columns::{REQUESTS, SHOWN};

/// By the id of the request, which every answer has in a header. Nothing is kept for longer than the logs are.
pub async fn trace(studio: &Studio, id: &str) -> Result<Value> {
    let requests = studio
        .rows(
            &format!("SELECT {SHOWN} FROM {REQUESTS} x WHERE request_id = $1 LIMIT 20"),
            &[&id],
        )
        .await?;
    let services = studio
        .rows(
            &format!(
                "SELECT jsonb_build_object('ts', ts - duration_us * interval \
             '1 microsecond', 'service', service, 'status', status, 'duration_ms', duration_us \
             / 1000.0, 'data', jsonb_build_object('method', method, 'path', path, 'route', \
             route, 'role', role, 'user', coalesce(actor, user_id), 'error', error, \
             'bytes_in', bytes_in, 'bytes_out', bytes_out, 'notes', coalesce(notes, '{{}}'))) \
             FROM {REQUESTS} x WHERE request_id = $1 LIMIT 20"
            ),
            &[&id],
        )
        .await?;
    let lines = studio
        .rows(
            "SELECT jsonb_build_object('ts', ts, 'source', source, \
             'level', level, 'message', message, 'fields', fields) FROM control.lines WHERE \
             request_id = $1 ORDER BY ts, id LIMIT 500",
            &[&id],
        )
        .await?;
    if requests.is_empty() && lines.is_empty() {
        return Err(Error::not_found(
            "Nothing is kept about that request. It may be older than a week.",
        ));
    }
    Ok(json!({"request_id": id, "requests": requests, "services": services, "logs": lines}))
}
