//! What a handler can return.

#[allow(missing_docs)]
pub mod shape;
mod sse;

pub use sse::{Event, IntoEvent, Sse};

use crate::{Body, Error, Json, Response};
use bytes::Bytes;
use http::{
    HeaderMap, HeaderName, HeaderValue, StatusCode,
    header::{CONTENT_TYPE, LOCATION},
};
use std::borrow::Cow;

/// What can be an answer.
///
/// Text, bytes, [`Json`], [`Html`], a [`Status`](crate::Status), a [`Redirect`], a `Result`, and
/// any of them with a status or headers in front: `(Status::CREATED, Json(user))`.
#[diagnostic::on_unimplemented(
    message = "`{Self}` cannot be an answer",
    note = "wrap it in `Json(…)`, or return text, a `Status`, or a `Result` of one of these"
)]
pub trait IntoResponse {
    /// Makes the answer.
    fn into_response(self) -> Response;
}

fn with_type(kind: &'static str, body: impl Into<Body>) -> Response {
    let mut answer = Response::new(body.into());
    answer.headers_mut().insert(CONTENT_TYPE, HeaderValue::from_static(kind));
    answer
}

const TEXT: &str = "text/plain; charset=utf-8";
const BYTES: &str = "application/octet-stream";

macro_rules! answers {
    ($($type:ty => |$it:ident| $answer:expr;)*) => {$(
        impl IntoResponse for $type {
            fn into_response(self) -> Response {
                let $it = self;
                $answer
            }
        }
    )*};
}

answers! {
    Response => |it| it;
    Body => |it| Response::new(it);
    () => |_it| Response::default();
    &'static str => |it| with_type(TEXT, it);
    String => |it| with_type(TEXT, it);
    Bytes => |it| with_type(BYTES, it);
    Vec<u8> => |it| with_type(BYTES, it);
}

impl IntoResponse for Cow<'static, str> {
    fn into_response(self) -> Response {
        match self {
            Cow::Borrowed(text) => text.into_response(),
            Cow::Owned(text) => text.into_response(),
        }
    }
}

impl IntoResponse for StatusCode {
    fn into_response(self) -> Response {
        let mut answer = Response::default();
        *answer.status_mut() = self;
        answer
    }
}

impl<T: IntoResponse> IntoResponse for (StatusCode, T) {
    fn into_response(self) -> Response {
        let mut answer = self.1.into_response();
        *answer.status_mut() = self.0;
        answer
    }
}

impl<T: IntoResponse> IntoResponse for (HeaderMap, T) {
    fn into_response(self) -> Response {
        let mut answer = self.1.into_response();
        answer.headers_mut().extend(self.0);
        answer
    }
}

/// `([("cache-control", "no-store")], "text")`
impl<const N: usize, K, V, T> IntoResponse for ([(K, V); N], T)
where
    K: TryInto<HeaderName, Error: Into<http::Error>>,
    V: TryInto<HeaderValue, Error: Into<http::Error>>,
    T: IntoResponse,
{
    fn into_response(self) -> Response {
        let mut answer = self.1.into_response();
        for (name, value) in self.0 {
            let header = name
                .try_into()
                .map_err(Into::into)
                .and_then(|name| Ok((name, value.try_into().map_err(Into::into)?)));
            match header {
                Ok((name, value)) => answer.headers_mut().insert(name, value),
                Err(error) => return Error::from(error).into_response(),
            };
        }
        answer
    }
}

impl<const N: usize, K, V, T> IntoResponse for (StatusCode, [(K, V); N], T)
where
    ([(K, V); N], T): IntoResponse,
{
    fn into_response(self) -> Response {
        (self.0, (self.1, self.2)).into_response()
    }
}

impl<T: IntoResponse, E: IntoResponse> IntoResponse for Result<T, E> {
    fn into_response(self) -> Response {
        match self {
            Ok(value) => value.into_response(),
            Err(error) => error.into_response(),
        }
    }
}

/// The status of its kind, and `{ "error": …, "message": … }`. The cause of an internal error goes
/// to the log, and not to the person who asked.
impl IntoResponse for Error {
    fn into_response(self) -> Response {
        if self.status() >= 500 {
            tracing::error!("{self:?}");
        }
        let status = StatusCode::from_u16(self.status());
        let status = status.unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
        let mut answer = (status, Json(self.body())).into_response();
        answer.extensions_mut().insert(Failed {
            code: self.code_str().to_owned(),
            message: self.message().to_owned(),
        });
        answer
    }
}

/// What went wrong, left in the extensions of an answer that was made of an [`Error`]: for a log
/// around the app, so that it does not have to read the body.
///
/// ```
/// use ax1s_http::{Failed, Next, Request, Response};
///
/// async fn log(req: Request, next: Next) -> Response {
///     let answer = next.run(req).await;
///     if let Some(failed) = answer.extensions().get::<Failed>() {
///         eprintln!("{}: {}", failed.code, failed.message);
///     }
///     answer
/// }
/// ```
#[derive(Debug, Clone)]
pub struct Failed {
    /// The short name, for programs.
    pub code: String,
    /// The message. That of an internal error is here too, though the person who asked does not
    /// see it.
    pub message: String,
}

/// A page.
#[derive(Debug, Clone, Default)]
pub struct Html<T>(pub T);

impl<T: Into<Body>> IntoResponse for Html<T> {
    fn into_response(self) -> Response {
        with_type("text/html; charset=utf-8", self.0)
    }
}

/// Sends the person somewhere else.
#[derive(Debug, Clone)]
pub struct Redirect {
    status: StatusCode,
    to: String,
}

impl Redirect {
    /// Go and look there (303). What you want after a form.
    pub fn to(address: impl Into<String>) -> Self {
        Self { status: StatusCode::SEE_OTHER, to: address.into() }
    }

    /// Ask the same thing there, this time (307).
    pub fn temporary(address: impl Into<String>) -> Self {
        Self { status: StatusCode::TEMPORARY_REDIRECT, to: address.into() }
    }

    /// Ask there from now on (308). Browsers remember it.
    pub fn permanent(address: impl Into<String>) -> Self {
        Self { status: StatusCode::PERMANENT_REDIRECT, to: address.into() }
    }
}

impl IntoResponse for Redirect {
    fn into_response(self) -> Response {
        (self.status, ([(LOCATION, self.to)], ())).into_response()
    }
}
