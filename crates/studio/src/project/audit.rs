//! What was done to the project, and what was asked of it.

use kernel::{Error, Result};
use serde_json::{Value, json};

use crate::client::Studio;
use crate::request::{Asked, asked, number};

/// One change, as the page lists it.
const AUDIT: &str = "jsonb_build_object('id', id::text, 'actor', actor, \
             'action', action, 'target', target, 'details', details, 'ip', ip, 'created_at', \
             at, 'updated_at', at)";
/// One request, as the page lists it.
const REQUEST: &str = "jsonb_build_object('id', id::text, 'request_id', request, \
             'service', service, 'area', service, 'method', method, 'path', path, 'route', \
             route, 'status', status, 'duration_ms', round(us / 1000.0, 2), 'started_at', at, \
             'created_at', at, 'role', role, 'user', coalesce(actor, user_id), 'ip', ip, \
             'country', country, 'user_agent', agent, 'error', error, 'notes', coalesce(notes, \
             '{}'), 'bytes_in', bytes_in, 'bytes_out', bytes_out)";

/// The latest changes, newest first.
pub async fn audits(studio: &Studio, limit: i64) -> Result<Vec<Value>> {
    studio
        .rows(
            &format!("SELECT {AUDIT} FROM pb.audit ORDER BY id DESC LIMIT $1"),
            &[&limit],
        )
        .await
}
/// The latest requests, newest first.
pub async fn requests(studio: &Studio, query: &Asked) -> Result<Value> {
    // `app`: what the app asked for, not what was done to the project
    let sql = format!(
        "SELECT {REQUEST} FROM control.requests WHERE (NOT $1 OR \
             service NOT IN ('project', 'other') AND path NOT LIKE '/%/v1/manage/%') ORDER BY \
             id DESC LIMIT $2"
    );
    Ok(json!({
        "data": studio
            .rows(
                &sql,
                &[
                    &(asked(query, "app") == Some("1")),
                    &number(query, "limit", 50, 1, 200),
                ],
            )
            .await?
    }))
}

/// One request, by the id its answer had or by its number in the list.
pub async fn request(studio: &Studio, id: &str) -> Result<Value> {
    Ok(studio
        .row(
            &format!(
                "SELECT {REQUEST} FROM control.requests WHERE request = $1 \
             OR id::text = $1 LIMIT 1"
            ),
            &[&id],
        )
        .await?
        .ok_or_else(|| {
            Error::not_found("Nothing is kept about that request. It may be older than a week.")
        })?)
}
