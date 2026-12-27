//! What an error of Postgres means.

use crate::{Error, Refused, error};
use tokio_postgres::error::SqlState;

/// The error of a query.
pub fn query(error: tokio_postgres::Error) -> Error {
    let Some(code) = error.code() else {
        return if error.is_closed() { error::unreachable(error) } else { error::other(error) };
    };
    let code = code.code().to_owned();
    let error = refused(error);
    match code.as_str() {
        "23505" | "23P01" => error::unique(error),
        "23503" => error::foreign_key(error),
        "23502" | "23514" | "22001" | "22003" => error::not_allowed(error),
        "40001" | "40P01" | "55P03" => error::retry(error),
        "57014" => error::timeout().because(error),
        "57P01" | "57P02" | "57P03" | "53300" => error::unreachable(error),
        _ => error::other(error),
    }
}

/// The error of connecting. A wrong password is a mistake in the settings, and says so.
pub fn connecting(error: tokio_postgres::Error) -> Error {
    match error.code() {
        Some(code) if code.code().starts_with("28") => {
            Error::internal("The database refused the user name or password.").because(error)
        }
        Some(code) if code.code().starts_with("3D") => {
            Error::internal("There is no database with this name.").because(error)
        }
        _ => error::unreachable(error),
    }
}

/// A statement was prepared before the table changed, or on another connection behind a pooler.
pub fn stale(error: &tokio_postgres::Error) -> bool {
    matches!(
        error.code(),
        Some(&SqlState::FEATURE_NOT_SUPPORTED | &SqlState::INVALID_SQL_STATEMENT_NAME)
    )
}

/// What Postgres said, apart from the library that heard it.
fn refused(error: tokio_postgres::Error) -> Refused {
    let Some(said) = error.as_db_error() else {
        return Refused { message: error.to_string(), ..Refused::default() };
    };
    let text = |text: Option<&str>| text.map(str::to_owned);
    Refused {
        code: said.code().code().to_owned(),
        message: said.message().to_owned(),
        detail: text(said.detail()),
        hint: text(said.hint()),
        table: text(said.table()),
        column: text(said.column()),
        constraint: text(said.constraint()),
    }
}
