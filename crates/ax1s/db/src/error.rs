//! One meaning for the same mistake in every database.

use crate::Error;
use std::fmt;

/// What the database itself said when it refused something. Find it with
/// `error.downcast_ref::<Refused>()`. For Postgres.
#[derive(Debug, Clone, Default)]
#[non_exhaustive]
pub struct Refused {
    /// The code of five letters: `23505` is something that exists already.
    pub code: String,
    /// What went wrong, in the words of the database.
    pub message: String,
    /// More about it.
    pub detail: Option<String>,
    /// What may help.
    pub hint: Option<String>,
    /// The table it is about.
    pub table: Option<String>,
    /// The column it is about.
    pub column: Option<String>,
    /// The rule it broke.
    pub constraint: Option<String>,
}

impl fmt::Display for Refused {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{} ({})", self.message, self.code)?;
        match &self.detail {
            Some(detail) => write!(f, ": {detail}"),
            None => Ok(()),
        }
    }
}

impl std::error::Error for Refused {}

/// Something with these values is there already.
pub(crate) fn unique(source: impl std::error::Error + Send + Sync + 'static) -> Error {
    Error::conflict("This already exists.").code("unique").because(source)
}

/// It points to something that is not there, or something still points to it.
pub(crate) fn foreign_key(source: impl std::error::Error + Send + Sync + 'static) -> Error {
    Error::conflict("This is connected to something that does not exist, or that still needs it.")
        .code("foreign_key")
        .because(source)
}

/// A value is missing or not allowed.
pub(crate) fn not_allowed(source: impl std::error::Error + Send + Sync + 'static) -> Error {
    Error::invalid("A value is missing or not allowed.").code("not_allowed").because(source)
}

/// Two changes were in each other's way. Trying again helps.
pub(crate) fn retry(source: impl std::error::Error + Send + Sync + 'static) -> Error {
    Error::conflict("Someone changed this at the same moment. Try again.")
        .code("retry")
        .because(source)
}

/// The database cannot be reached.
pub(crate) fn unreachable(source: impl std::error::Error + Send + Sync + 'static) -> Error {
    Error::unavailable("The database cannot be reached.").because(source)
}

/// Anything else is a mistake in the program.
pub(crate) fn other(source: impl std::error::Error + Send + Sync + 'static) -> Error {
    Error::internal("The database refused a query.").because(source)
}

/// It took longer than allowed.
pub(crate) fn timeout() -> Error {
    Error::timeout("The database took too long.")
}

/// Every connection was in use for too long.
#[cfg(any(feature = "postgres", feature = "mysql", feature = "sqlite"))]
pub(crate) fn busy() -> Error {
    Error::unavailable("Every connection to the database is in use.").code("busy")
}
