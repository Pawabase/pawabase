//! One error for everything: what kind it is, what to tell the person, and what caused it.

use serde_json::{Value, json};
use std::{borrow::Cow, error::Error as StdError, fmt};

/// `Result<T, ax1s_core::Error>`. Plain `Result` is `Result<()>`.
pub type Result<T = (), E = Error> = std::result::Result<T, E>;

/// What went wrong, in a word. Each kind has its own HTTP status.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[non_exhaustive]
pub enum Kind {
    /// What was sent is not right (400).
    Invalid,
    /// We do not know who is asking (401).
    Unauthorized,
    /// We know who is asking, and they may not (403).
    Forbidden,
    /// It does not exist (404).
    NotFound,
    /// It does not fit what is there already (409).
    Conflict,
    /// More was sent than is taken (413).
    TooLarge,
    /// Asked too often (429).
    TooMany,
    /// Something here broke (500).
    Internal,
    /// Something we need cannot be reached (503).
    Unavailable,
    /// It took too long (504).
    Timeout,
}

impl Kind {
    /// The HTTP status of this kind.
    pub const fn status(self) -> u16 {
        match self {
            Kind::Invalid => 400,
            Kind::Unauthorized => 401,
            Kind::Forbidden => 403,
            Kind::NotFound => 404,
            Kind::Conflict => 409,
            Kind::TooLarge => 413,
            Kind::TooMany => 429,
            Kind::Internal => 500,
            Kind::Unavailable => 503,
            Kind::Timeout => 504,
        }
    }

    /// The code given to errors that do not set their own.
    pub const fn code(self) -> &'static str {
        match self {
            Kind::Invalid => "invalid",
            Kind::Unauthorized => "unauthorized",
            Kind::Forbidden => "forbidden",
            Kind::NotFound => "not_found",
            Kind::Conflict => "conflict",
            Kind::TooLarge => "too_large",
            Kind::TooMany => "too_many",
            Kind::Internal => "internal",
            Kind::Unavailable => "unavailable",
            Kind::Timeout => "timeout",
        }
    }
}

/// An error of any kind. `?` turns every other error into one, as [`Kind::Internal`].
///
/// It is one pointer wide, so a `Result` stays small. Like `anyhow::Error`, it does not implement
/// `std::error::Error` itself; that is what lets `?` take anything.
pub struct Error(Box<Inner>);

struct Inner {
    kind: Kind,
    code: Cow<'static, str>,
    message: Cow<'static, str>,
    details: Option<Value>,
    source: Option<Box<dyn StdError + Send + Sync>>,
    status: Option<u16>,
}

macro_rules! kinds {
    ($($(#[$doc:meta])* $name:ident => $kind:ident;)*) => {
        $($(#[$doc])*
        pub fn $name(message: impl Into<Cow<'static, str>>) -> Self {
            Self::new(Kind::$kind, message)
        })*
    };
}

impl Error {
    /// An error of this kind, with a message for the person who asked.
    pub fn new(kind: Kind, message: impl Into<Cow<'static, str>>) -> Self {
        Self(Box::new(Inner {
            kind,
            code: Cow::Borrowed(kind.code()),
            message: message.into(),
            details: None,
            source: None,
            status: None,
        }))
    }

    kinds! {
        /// What was sent is not right (400).
        invalid => Invalid;
        /// We do not know who is asking (401).
        unauthorized => Unauthorized;
        /// They may not do this (403).
        forbidden => Forbidden;
        /// It does not exist (404).
        not_found => NotFound;
        /// It does not fit what is there already (409).
        conflict => Conflict;
        /// More was sent than is taken (413).
        too_large => TooLarge;
        /// Asked too often (429).
        too_many => TooMany;
        /// Something here broke (500). The message is for logs: callers do not see it.
        internal => Internal;
        /// Something we need cannot be reached (503).
        unavailable => Unavailable;
        /// It took too long (504).
        timeout => Timeout;
    }

    /// A short name for programs to look at, instead of the kind's own.
    pub fn code(mut self, code: impl Into<Cow<'static, str>>) -> Self {
        self.0.code = code.into();
        self
    }

    /// More about it, sent along with the message.
    pub fn details(mut self, details: impl Into<Value>) -> Self {
        self.0.details = Some(details.into());
        self
    }

    /// Another HTTP status than its kind has, such as 422.
    pub fn with_status(mut self, status: u16) -> Self {
        self.0.status = Some(status);
        self
    }

    /// What caused it. It goes to logs, never to the person who asked.
    pub fn because(mut self, source: impl Into<Box<dyn StdError + Send + Sync>>) -> Self {
        self.0.source = Some(source.into());
        self
    }

    /// Which kind it is.
    pub fn kind(&self) -> Kind {
        self.0.kind
    }

    /// Its HTTP status.
    pub fn status(&self) -> u16 {
        self.0.status.unwrap_or(self.0.kind.status())
    }

    /// Its short name.
    pub fn code_str(&self) -> &str {
        &self.0.code
    }

    /// Its message, also for internal errors. See [`Error::body`] for what a caller may see.
    pub fn message(&self) -> &str {
        &self.0.message
    }

    /// What was added with [`Error::details`].
    pub fn details_ref(&self) -> Option<&Value> {
        self.0.details.as_ref()
    }

    /// What caused it.
    pub fn source(&self) -> Option<&(dyn StdError + Send + Sync + 'static)> {
        self.0.source.as_deref()
    }

    /// The cause, if it is a `T`.
    pub fn downcast_ref<T: StdError + 'static>(&self) -> Option<&T> {
        self.0.source.as_ref()?.downcast_ref()
    }

    /// What to send to the person who asked. An internal error says nothing about itself.
    pub fn body(&self) -> Value {
        if self.0.kind == Kind::Internal {
            return json!({ "error": "internal", "message": "Something went wrong." });
        }
        let mut body = json!({ "error": self.0.code, "message": self.0.message });
        if let Some(details) = &self.0.details {
            body["details"] = details.clone();
        }
        body
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0.message)
    }
}

/// Written for people, because `main` prints errors this way.
impl fmt::Debug for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{} ({})", self.0.message, self.0.code)?;
        if let Some(details) = &self.0.details {
            write!(f, "\n  details: {details}")?;
        }
        let mut source = self.0.source.as_deref().map(|e| e as &(dyn StdError + 'static));
        while let Some(cause) = source {
            let text = cause.to_string();
            if text != self.0.message {
                write!(f, "\n  because: {text}")?;
            }
            source = cause.source();
        }
        Ok(())
    }
}

impl<E: StdError + Send + Sync + 'static> From<E> for Error {
    fn from(error: E) -> Self {
        Self::internal(error.to_string()).because(error)
    }
}

/// The other way, for libraries that want a standard error.
impl From<Error> for Box<dyn StdError + Send + Sync> {
    fn from(error: Error) -> Self {
        Box::new(Standard(error))
    }
}

struct Standard(Error);

impl fmt::Display for Standard {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt::Display::fmt(&self.0, f)
    }
}

impl fmt::Debug for Standard {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        fmt::Debug::fmt(&self.0, f)
    }
}

impl StdError for Standard {
    fn source(&self) -> Option<&(dyn StdError + 'static)> {
        self.0.source().map(|source| source as _)
    }
}

/// Turns nothing, or another error, into an error of the kind you want.
pub trait OrError<T>: Sized {
    /// Gives `T`, or an error of this kind.
    fn or_error(self, kind: Kind, message: impl Into<Cow<'static, str>>) -> Result<T>;

    /// Gives `T`, or [`Error::not_found`].
    fn or_not_found(self, message: impl Into<Cow<'static, str>>) -> Result<T> {
        self.or_error(Kind::NotFound, message)
    }

    /// Gives `T`, or [`Error::invalid`].
    fn or_invalid(self, message: impl Into<Cow<'static, str>>) -> Result<T> {
        self.or_error(Kind::Invalid, message)
    }

    /// Gives `T`, or [`Error::unauthorized`].
    fn or_unauthorized(self, message: impl Into<Cow<'static, str>>) -> Result<T> {
        self.or_error(Kind::Unauthorized, message)
    }

    /// Gives `T`, or [`Error::forbidden`].
    fn or_forbidden(self, message: impl Into<Cow<'static, str>>) -> Result<T> {
        self.or_error(Kind::Forbidden, message)
    }

    /// Gives `T`, or [`Error::unavailable`].
    fn or_unavailable(self, message: impl Into<Cow<'static, str>>) -> Result<T> {
        self.or_error(Kind::Unavailable, message)
    }
}

impl<T> OrError<T> for Option<T> {
    fn or_error(self, kind: Kind, message: impl Into<Cow<'static, str>>) -> Result<T> {
        self.ok_or_else(|| Error::new(kind, message))
    }
}

impl<T, E: StdError + Send + Sync + 'static> OrError<T> for std::result::Result<T, E> {
    fn or_error(self, kind: Kind, message: impl Into<Cow<'static, str>>) -> Result<T> {
        self.map_err(|error| Error::new(kind, message).because(error))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn any_error_becomes_one_and_keeps_its_cause_to_itself() {
        fn read() -> Result<i32> {
            Ok("x".parse::<i32>()?)
        }
        let error = read().unwrap_err();
        assert_eq!(error.kind(), Kind::Internal);
        assert!(error.downcast_ref::<std::num::ParseIntError>().is_some());
        assert_eq!(error.body()["message"], "Something went wrong.");
    }

    #[test]
    fn details_and_codes_are_sent() {
        let error = Error::conflict("Taken.").code("taken").details(json!({ "name": "ada" }));
        assert_eq!(
            error.body(),
            json!({ "error": "taken", "message": "Taken.", "details": { "name": "ada" } })
        );
        assert_eq!(error.status(), 409);
        assert_eq!(error.with_status(422).status(), 422);
        assert_eq!(size_of::<Error>(), size_of::<usize>());
    }
}
