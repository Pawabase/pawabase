//! Other libraries' errors as ours.

use ax1s_db::Refused;
use ax1s_http::Status;
use serde_json::json;

use super::Error;

impl From<anyhow::Error> for Error {
    /// One of ours that went through `anyhow` comes out as it was.
    fn from(error: anyhow::Error) -> Self {
        match error.downcast::<Error>() {
            Ok(error) => error,
            Err(error) => Self::internal(format!("{error:#}")),
        }
    }
}

impl From<&Refused> for Error {
    /// What Postgres refused because of what was sent is told in its own words; everything else
    /// is ours.
    ///
    /// The codes are Postgres's: <https://www.postgresql.org/docs/current/errcodes-appendix.html>.
    fn from(refused: &Refused) -> Self {
        match refused.code.as_str() {
            // unique_violation
            "23505" => {
                let message = refused.detail.as_deref().unwrap_or("That already exists.");
                with_field(Self::conflict(message), refused).code("already_exists")
            }
            // foreign_key_violation
            "23503" => {
                let message = refused
                    .detail
                    .as_deref()
                    .unwrap_or("It points to a record that does not exist.");
                with_field(Self::conflict(message), refused).code("missing_reference")
            }
            // not_null_violation
            "23502" => {
                let field = refused.column.as_deref().unwrap_or("A field");
                with_field(not_valid(format!("{field} is required.")), refused)
            }
            // a check that failed, and values that are not of the field's type or do not fit
            "23514" | "22P02" | "22003" | "22007" | "22008" | "22001" | "22023" | "42804" => {
                with_field(not_valid(&refused.message), refused)
            }
            // query_canceled: statement_timeout
            "57014" => Self::new(Status::GATEWAY_TIMEOUT, "too_slow", "The query took too long."),
            // serialization_failure, deadlock_detected
            "40001" | "40P01" => Self::conflict("Two changes met. Try again.").code("try_again"),
            // insufficient_privilege: someone's own SQL that wants more than it may
            "42501" => Self::forbidden(&refused.message),
            // someone's own SQL, or a change to a table, that Postgres would not do
            code if ["42", "0A", "2BP", "2200"].iter().any(|class| code.starts_with(*class)) => {
                Self::invalid(&refused.message).code("sql_error")
            }
            // raised by our own SQL: pb.deny()
            "PB403" => Self::forbidden("You may not do that."),
            _ => Self::internal(refused),
        }
    }
}

impl From<ax1s_core::Error> for Error {
    /// What the database refused, or what a body could not be read for: that it is too large, or
    /// ended early.
    fn from(error: ax1s_core::Error) -> Self {
        if let Some(refused) = error.downcast_ref::<Refused>() {
            return refused.into();
        }
        if error.code_str() == "busy" {
            return Self::unavailable("The database is busy. Try again in a moment.");
        }
        match Status::from_u16(error.status()) {
            Ok(Status::PAYLOAD_TOO_LARGE) => {
                Self::new(Status::PAYLOAD_TOO_LARGE, "payload_too_large", error.message())
            }
            Ok(status) if status.is_client_error() => {
                Self::new(status, "invalid_request", error.message())
            }
            _ => Self::internal(format!("{error:?}")),
        }
    }
}

fn not_valid(message: impl Into<String>) -> Error {
    Error::new(Status::UNPROCESSABLE_ENTITY, "validation_failed", message)
}

/// Adds which field, or which constraint, it is about.
fn with_field(error: Error, refused: &Refused) -> Error {
    match refused.column.as_ref().or(refused.constraint.as_ref()) {
        Some(name) => error.details(json!({"field": name})),
        None => error,
    }
}
