//! One shape for everything that goes wrong:
//! `{"error": "code", "message": "A sentence for a person."}`.
//!
//! The code is for programs and never changes; the message is for people and may. `convert` turns
//! other libraries' errors into this one, so handlers can use `?` on everything.

mod convert;

use ax1s_core::Kind;
use ax1s_http::{Failed, HeaderValue, IntoResponse, Response, Status, header::RETRY_AFTER};
use std::fmt;

use serde_json::{Value, json};

use crate::engine::Json;

pub type Result<T, E = Error> = std::result::Result<T, E>;

#[derive(Debug)]
pub struct Error {
    pub status: Status,
    pub code: &'static str,
    pub message: String,
    /// More for programs, for example which field it is about.
    pub details: Option<Value>,
    /// Seconds after which trying again makes sense.
    pub retry_after: Option<u64>,
}

impl Error {
    pub fn new(status: Status, code: &'static str, message: impl Into<String>) -> Self {
        Self { status, code, message: message.into(), details: None, retry_after: None }
    }

    pub fn invalid(message: impl Into<String>) -> Self {
        Self::new(Status::BAD_REQUEST, "invalid_request", message)
    }

    pub fn unauthorized(message: impl Into<String>) -> Self {
        Self::new(Status::UNAUTHORIZED, "unauthorized", message)
    }

    pub fn forbidden(message: impl Into<String>) -> Self {
        Self::new(Status::FORBIDDEN, "forbidden", message)
    }

    pub fn not_found(message: impl Into<String>) -> Self {
        Self::new(Status::NOT_FOUND, "not_found", message)
    }

    pub fn conflict(message: impl Into<String>) -> Self {
        Self::new(Status::CONFLICT, "conflict", message)
    }

    pub fn too_many(message: impl Into<String>, retry_after: u64) -> Self {
        Self {
            retry_after: Some(retry_after),
            ..Self::new(Status::TOO_MANY_REQUESTS, "rate_limit_exceeded", message)
        }
    }

    pub fn unavailable(message: impl Into<String>) -> Self {
        Self::new(Status::SERVICE_UNAVAILABLE, "unavailable", message)
    }

    /// Something of ours broke: it is logged, and the caller is told nothing about it.
    pub fn internal(cause: impl fmt::Display) -> Self {
        tracing::error!(error = %cause, "request failed");
        Self::new(Status::INTERNAL_SERVER_ERROR, "internal", "Something went wrong on our side.")
    }

    /// The same with a code that says more than its status does.
    pub fn code(mut self, code: &'static str) -> Self {
        self.code = code;
        self
    }

    pub fn details(mut self, details: Value) -> Self {
        self.details = Some(details);
        self
    }

    /// The same for an argument of a handler: those fail with the error of `ax1s_http`.
    ///
    /// Never use `?` for that. It takes any error for one of ours that broke.
    pub fn into_http(self) -> ax1s_http::Error {
        let kind = match self.status.as_u16() {
            500.. => Kind::Internal,
            _ => Kind::Invalid,
        };
        let error = ax1s_http::Error::new(kind, self.message)
            .code(self.code)
            .with_status(self.status.as_u16());
        match self.details {
            Some(details) => error.details(details),
            None => error,
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(formatter, "{}: {}", self.code, self.message)
    }
}

impl std::error::Error for Error {}

impl IntoResponse for Error {
    fn into_response(self) -> Response {
        // The request log reads this from the answer.
        let said = Failed { code: self.code.into(), message: self.message.clone() };
        let mut body = json!({"error": self.code, "message": self.message});
        if let Some(details) = self.details {
            body["details"] = details;
        }
        let mut response = (self.status, Json(body)).into_response();
        response.extensions_mut().insert(said);
        if let Some(seconds) = self.retry_after {
            response.headers_mut().insert(RETRY_AFTER, HeaderValue::from(seconds));
        }
        response
    }
}
