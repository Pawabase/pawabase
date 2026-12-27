//! What a call from Studio comes to, and the answers many pages share.

use crate::engine::{Error, Result};
use axum::http::StatusCode;
use serde_json::{Value, json};

/// What a call came to: a body, or a body with a status of its own.
pub enum Answer {
    Ok(Value),
    With(StatusCode, Value),
}

impl From<Value> for Answer {
    fn from(body: Value) -> Self {
        Self::Ok(body)
    }
}
impl Answer {
    /// The status and the body that are sent.
    pub fn parts(self) -> (StatusCode, Value) {
        match self {
            Self::Ok(body) => (StatusCode::OK, body),
            Self::With(status, body) => (status, body),
        }
    }
}
/// The answer to a change that has nothing to show.
pub fn done() -> Result<Answer> {
    Ok(json!({"ok": true}).into())
}
/// There is no such address.
pub fn nothing() -> Error {
    Error::not_found("There is nothing at this address.")
}
/// Something the pages offer that this server does not do yet. Said, not pretended.
pub fn later(what: &str) -> Error {
    Error::new(
        StatusCode::NOT_IMPLEMENTED,
        "not_here_yet",
        format!("{what} is not in this version of the server yet."),
    )
}
