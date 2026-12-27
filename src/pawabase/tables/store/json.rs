//! JSON in and out, without taking it apart in between.

use crate::engine::{Error, Result};
use axum::{
    body::Body,
    http::{StatusCode, header::CONTENT_TYPE},
    response::Response,
};
use serde_json::Value;

/// An answer whose body is JSON already.
pub fn json_response(status: StatusCode, body: String) -> Response {
    Response::builder()
        .status(status)
        .header(CONTENT_TYPE, "application/json")
        .body(Body::from(body))
        .unwrap_or_default()
}

/// Reads a body as JSON, whatever its `Content-Type` says.
pub fn read_json(body: &[u8]) -> Result<Value> {
    serde_json::from_slice(body)
        .map_err(|e| Error::invalid(format!("The body is not JSON: {e}")).code("invalid_json"))
}
