//! Telling where in which file it went wrong.

use ax1s_core::{Error, Kind};

/// What the database itself said, instead of our word for it.
pub(crate) fn cause(error: &Error) -> String {
    let mut text = String::new();
    let mut next = error.source().map(|first| first as &dyn std::error::Error);
    while let Some(cause) = next {
        let more = cause.to_string();
        if !text.contains(&more) {
            text = if text.is_empty() {
                more
            } else {
                format!("{text}: {more}")
            };
        }
        next = cause.source();
    }
    if text.is_empty() {
        error.message().to_owned()
    } else {
        text
    }
}

/// Whether we do not know if the database did it.
pub(crate) fn unsure(error: &Error) -> bool {
    matches!(error.kind(), Kind::Unavailable | Kind::Timeout)
}

/// An error of the database, with the place in the file and what that means.
pub(crate) fn failed(place: &str, error: &Error, then: &str) -> Error {
    let kind = if unsure(error) {
        error.kind()
    } else {
        Kind::Internal
    };
    Error::new(kind, format!("{place}: {}{then}", cause(error))).code("migration_failed")
}
