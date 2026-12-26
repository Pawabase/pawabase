//! Reading what a request brings.

use axum::{
    body::Bytes,
    extract::{FromRequest, Request},
    http::StatusCode,
};
use kernel::{Error, Result};
use serde::de::DeserializeOwned;

/// A 422: the request was understood, but a value in it cannot be used.
pub fn unprocessable(message: impl Into<String>) -> Error {
    Error::new(
        StatusCode::UNPROCESSABLE_ENTITY,
        "validation_failed",
        message,
    )
}

/// A JSON body. None at all counts as an empty one.
///
/// What could not be read is not repeated in the error, because it may be a password.
pub struct Body<T>(pub T);

impl<T: DeserializeOwned, S: Send + Sync> FromRequest<S> for Body<T> {
    type Rejection = Error;
    async fn from_request(request: Request, state: &S) -> Result<Self> {
        let bytes = Bytes::from_request(request, state).await.map_err(|_| {
            Error::new(
                StatusCode::PAYLOAD_TOO_LARGE,
                "payload_too_large",
                "That is more than this address takes.",
            )
        })?;
        let read = if bytes.is_empty() {
            serde_json::from_slice(b"{}")
        } else {
            serde_json::from_slice(&bytes)
        };
        read.map(Self).map_err(|e| {
            // what was sent is not said back: it may be a password
            let text = e.to_string();
            let safe = if text.starts_with("missing field") || text.starts_with("unknown field") {
                text.split(" at line")
                    .next()
                    .unwrap_or_default()
                    .split(", expected")
                    .next()
                    .unwrap_or_default()
                    .to_owned()
            } else {
                "not what this address expects".into()
            };
            unprocessable(format!("The body could not be read: {safe}."))
        })
    }
}

/// `Some(None)` when a field was sent as null, `None` when it was not sent.
pub fn sent<'de, T: serde::Deserialize<'de>, D: serde::Deserializer<'de>>(
    d: D,
) -> std::result::Result<Option<Option<T>>, D::Error> {
    serde::Deserialize::deserialize(d).map(Some)
}

/// Which page of a list is asked for.
#[derive(serde::Deserialize, Default)]
pub struct Paging {
    page: Option<String>,
    per_page: Option<String>,
}

impl Paging {
    /// The page and how many are on it, with anything unusable replaced by the usual: page 1, 50 on
    /// each, 200 at most.
    pub fn read(&self) -> (i64, i64) {
        let number = |v: &Option<String>, d: i64| {
            v.as_deref()
                .and_then(|v| v.parse::<i64>().ok())
                .unwrap_or(d)
        };
        (
            number(&self.page, 1).clamp(1, 1_000_000),
            number(&self.per_page, 50).clamp(1, 200),
        )
    }
}
