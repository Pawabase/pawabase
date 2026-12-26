//! A name for every request, to find it again in logs.

use ax1s_core::{Error, Id, Result};
use ax1s_http::{FromParts, HeaderName, HeaderValue, Middleware, Next, Parts, Request, Response};
use std::{fmt, ops::Deref, sync::Arc};

/// Gives every request an id and sends it back in `X-Request-Id`.
///
/// An id that came with the request is kept when it is 1 to 128 letters, digits and `-_.:`, so that
/// one id goes through all your servers. Handlers read it with [`ReqId`], and [`Log`](crate::Log)
/// writes it down.
///
/// ```
/// use ax1s_http::App;
/// use ax1s_middleware::{ReqId, RequestId};
///
/// let app = App::new()
///     .wrap(RequestId::new())
///     .get("/", async |id: ReqId| format!("This is request {id}."));
/// ```
#[derive(Debug, Clone)]
pub struct RequestId {
    header: HeaderName,
    trust: bool,
}

/// The id of this request, made by [`RequestId`]. It is an extractor, and in the request's
/// extensions.
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct ReqId(Arc<str>);

impl RequestId {
    /// Uses the header `X-Request-Id`.
    pub fn new() -> Self {
        Self {
            header: HeaderName::from_static("x-request-id"),
            trust: true,
        }
    }

    /// Uses another header.
    ///
    /// # Panics
    /// When this cannot be the name of a header.
    #[track_caller]
    pub fn header(mut self, name: &str) -> Self {
        self.header = name
            .parse()
            .unwrap_or_else(|_| panic!("{name:?} is not a header name."));
        self
    }

    /// Always makes a new id, whatever the caller sent.
    pub fn always_new(mut self) -> Self {
        self.trust = false;
        self
    }
}

impl Default for RequestId {
    fn default() -> Self {
        Self::new()
    }
}

impl Middleware for RequestId {
    async fn call(&self, mut req: Request, next: Next) -> Response {
        let sent = req.headers().get(&self.header).filter(|_| self.trust);
        let id: Arc<str> = match sent
            .and_then(|id| id.to_str().ok())
            .filter(|id| is_sane(id))
        {
            Some(id) => id.into(),
            None => Id::new().to_string().into(),
        };
        // Both kinds of id are only letters, digits and a few signs, so this always works.
        let value = HeaderValue::from_str(&id).ok();
        if let Some(value) = &value {
            req.headers_mut().insert(&self.header, value.clone());
        }
        req.extensions_mut().insert(ReqId(id));

        let mut response = next.run(req).await;
        if let Some(value) = value {
            response.headers_mut().insert(&self.header, value);
        }
        response
    }
}

fn is_sane(id: &str) -> bool {
    (1..=128).contains(&id.len())
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"-_.:".contains(&b))
}

impl FromParts for ReqId {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let id = parts.extensions.get::<ReqId>().cloned();
        id.ok_or_else(|| Error::internal("There is no request id: add `.wrap(RequestId::new())`."))
    }
}

impl Deref for ReqId {
    type Target = str;

    fn deref(&self) -> &str {
        &self.0
    }
}

impl fmt::Display for ReqId {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.pad(&self.0)
    }
}
