//! Arguments of handlers: each reads a part of the request.

mod given;
mod path;
mod query;
mod shared;
#[cfg(feature = "validate")]
mod valid;

pub use given::{Given, Peer};
pub use path::Path;
pub use query::{Form, Query};
pub use shared::Use;
#[cfg(feature = "validate")]
pub use valid::Valid;

use crate::{Body, Request, Result, shared::Needs};
use bytes::Bytes;
use http::{HeaderMap, Method, Uri, request::Parts};

/// Reads something from a request without its body. Implement it for arguments of your own:
///
/// ```
/// use ax1s_http::{Error, FromParts, OrError, Parts, Result};
///
/// struct Language(String);
///
/// impl FromParts for Language {
///     async fn from_parts(parts: &mut Parts) -> Result<Self> {
///         let header = parts.headers.get("accept-language").and_then(|value| value.to_str().ok());
///         header.map(|text| Language(text.into())).or_invalid("Say which language you want.")
///     }
/// }
/// ```
#[diagnostic::on_unimplemented(
    message = "`{Self}` cannot be read from a request, or only as the last argument",
    note = "arguments that take the body, such as `Json`, `Form` and `Body`, have to be the last"
)]
pub trait FromParts: Sized {
    /// Reads it. The error is the answer.
    fn from_parts(parts: &mut Parts) -> impl Future<Output = Result<Self>> + Send;

    /// What it needs from the app, so that a missing `.with(…)` is found when the app starts.
    fn needs(_: &mut Needs) {}
}

/// Marks what is read with [`FromParts`].
pub struct ViaParts;

/// Marks what takes the whole request.
pub struct ViaRequest;

/// Reads something from a whole request, body and all. Only for the last argument.
#[diagnostic::on_unimplemented(
    message = "`{Self}` cannot be read from a request",
    note = "use `Path`, `Query`, `Use`, `Json`, …, or implement `FromParts` or `FromRequest`"
)]
pub trait FromRequest<Via = ViaRequest>: Sized {
    /// Reads it. The error is the answer.
    fn from_request(req: Request) -> impl Future<Output = Result<Self>> + Send;

    /// What it needs from the app.
    fn needs(_: &mut Needs) {}
}

impl<T: FromParts> FromRequest<ViaParts> for T {
    async fn from_request(req: Request) -> Result<Self> {
        T::from_parts(&mut req.into_parts().0).await
    }

    fn needs(needs: &mut Needs) {
        T::needs(needs);
    }
}

impl FromRequest for Request {
    async fn from_request(req: Request) -> Result<Self> {
        Ok(req)
    }
}

impl FromRequest for Body {
    async fn from_request(req: Request) -> Result<Self> {
        Ok(req.into_body())
    }
}

/// The whole body. The app's `max_body` is the limit.
impl FromRequest for Bytes {
    async fn from_request(req: Request) -> Result<Self> {
        req.into_body().bytes(usize::MAX).await
    }
}

/// The whole body, which has to be text.
impl FromRequest for String {
    async fn from_request(req: Request) -> Result<Self> {
        let bytes = Bytes::from_request(req).await?;
        String::from_utf8(bytes.into())
            .map_err(|_| crate::Error::invalid("The body has to be text in UTF-8."))
    }
}

macro_rules! parts {
    ($($type:ty: $field:ident;)*) => {$(
        impl FromParts for $type {
            async fn from_parts(parts: &mut Parts) -> Result<Self> {
                Ok(parts.$field.clone())
            }
        }
    )*};
}

parts! {
    Method: method;
    Uri: uri;
    HeaderMap: headers;
}

/// `None` when it cannot be read.
impl<T: FromParts> FromParts for Option<T> {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        Ok(T::from_parts(parts).await.ok())
    }
}
