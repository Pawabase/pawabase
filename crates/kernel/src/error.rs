//! One shape for everything that goes wrong: `{"error": "code", "message": "A sentence for a person."}`.

use axum::{Json, http::{HeaderValue, StatusCode}, response::{IntoResponse, Response}};
use serde_json::{Value, json};

pub type Result<T, E = Error> = std::result::Result<T, E>;

#[derive(Debug)]
pub struct Error { pub status: StatusCode, pub code: &'static str, pub message: String, pub details: Option<Value>, pub retry_after: Option<u64> }

impl Error {
    pub fn new(status: StatusCode, code: &'static str, message: impl Into<String>) -> Self {
        Self { status, code, message: message.into(), details: None, retry_after: None }
    }
    pub fn invalid(message: impl Into<String>) -> Self { Self::new(StatusCode::BAD_REQUEST, "invalid_request", message) }
    pub fn unauthorized(message: impl Into<String>) -> Self { Self::new(StatusCode::UNAUTHORIZED, "unauthorized", message) }
    pub fn forbidden(message: impl Into<String>) -> Self { Self::new(StatusCode::FORBIDDEN, "forbidden", message) }
    pub fn not_found(message: impl Into<String>) -> Self { Self::new(StatusCode::NOT_FOUND, "not_found", message) }
    pub fn conflict(message: impl Into<String>) -> Self { Self::new(StatusCode::CONFLICT, "conflict", message) }
    pub fn too_many(message: impl Into<String>, retry_after: u64) -> Self {
        Self { retry_after: Some(retry_after), ..Self::new(StatusCode::TOO_MANY_REQUESTS, "rate_limit_exceeded", message) }
    }
    pub fn unavailable(message: impl Into<String>) -> Self { Self::new(StatusCode::SERVICE_UNAVAILABLE, "unavailable", message) }
    /// Something of ours broke: it is logged, and the caller is told nothing about it.
    pub fn internal(cause: impl std::fmt::Display) -> Self {
        tracing::error!(error = %cause, "request failed");
        Self::new(StatusCode::INTERNAL_SERVER_ERROR, "internal", "Something went wrong on our side.")
    }
    pub fn code(mut self, code: &'static str) -> Self { self.code = code; self }
    pub fn details(mut self, details: Value) -> Self { self.details = Some(details); self }
}
impl std::fmt::Display for Error { fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result { write!(f, "{}: {}", self.code, self.message) } }
impl std::error::Error for Error {}

/// Left on the answer, for the request log.
#[derive(Clone, Debug)]
pub struct Said { pub code: &'static str, pub message: String }
impl IntoResponse for Error {
    fn into_response(self) -> Response {
        let said = Said { code: self.code, message: self.message.clone() };
        let mut body = json!({"error": self.code, "message": self.message});
        if let Some(details) = self.details { body["details"] = details; }
        let mut response = (self.status, Json(body)).into_response();
        response.extensions_mut().insert(said);
        if let Some(seconds) = self.retry_after { response.headers_mut().insert("retry-after", HeaderValue::from(seconds)); }
        response
    }
}
impl From<anyhow::Error> for Error { fn from(e: anyhow::Error) -> Self { match e.downcast::<Error>() { Ok(e) => e, Err(e) => Self::internal(format!("{e:#}")) } } }
impl From<deadpool_postgres::PoolError> for Error {
    fn from(e: deadpool_postgres::PoolError) -> Self {
        match e { deadpool_postgres::PoolError::Timeout(_) => Self::unavailable("The database is busy. Try again in a moment."), other => Self::internal(other) }
    }
}
impl From<tokio_postgres::Error> for Error {
    /// What Postgres refused because of what was sent is told in its own words; everything else is ours.
    fn from(e: tokio_postgres::Error) -> Self {
        let Some(db) = e.as_db_error() else { return Self::internal(e) };
        let field = |e: Self| match db.column().or(db.constraint()) { Some(name) => e.details(json!({"field": name})), None => e };
        match db.code().code() {
            "23505" => field(Self::conflict(db.detail().unwrap_or("That already exists.").to_owned())).code("already_exists"),
            "23503" => field(Self::conflict(db.detail().unwrap_or("It points to a record that does not exist.").to_owned())).code("missing_reference"),
            "23502" => field(Self::new(StatusCode::UNPROCESSABLE_ENTITY, "validation_failed", format!("{} is required.", db.column().unwrap_or("A field")))),
            "23514" | "22P02" | "22003" | "22007" | "22008" | "22001" | "22023" | "42804" => field(Self::new(StatusCode::UNPROCESSABLE_ENTITY, "validation_failed", db.message())),
            "57014" => Self::new(StatusCode::GATEWAY_TIMEOUT, "too_slow", "The query took too long."),
            "40001" | "40P01" => Self::conflict("Two changes met. Try again.").code("try_again"),
            // someone's own SQL, or a change to a table, that Postgres would not do
            "42501" => Self::forbidden(db.message()),
            code if code.starts_with("42") || code.starts_with("0A") || code.starts_with("2BP") || code.starts_with("2200") => Self::invalid(db.message()).code("sql_error"),
            // raised by our own SQL: pb.deny()
            "PB403" => Self::forbidden("You may not do that."),
            _ => Self::internal(e),
        }
    }
}
