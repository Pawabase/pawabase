//! The app without a port, for tests.

use crate::{Body, Request, Response, connection::Connection, router::Router};
use ax1s_core::Error;
use bytes::Bytes;
use http::{HeaderName, HeaderValue, Method, StatusCode, Uri, header};
use serde::{Serialize, de::DeserializeOwned};
use std::{fmt, net::SocketAddr, pin::Pin, sync::Arc};

/// The app without a port. Made by [`Axis::test`](crate::Axis::test).
///
/// ```
/// # tokio::runtime::Builder::new_current_thread().build().unwrap().block_on(async {
/// use ax1s_http::{Axis, get, options};
///
/// let app = Axis::new(options! { routes: [get("/", async || "Hello")] }).test();
/// let reply = app.get("/").await;
/// assert_eq!(reply.status(), 200);
/// assert_eq!(reply.text(), "Hello");
/// # });
/// ```
#[derive(Clone)]
pub struct TestApp {
    router: Arc<Router>,
    max_body: usize,
}

macro_rules! methods {
    ($($name:ident $method:ident;)*) => {$(
        #[doc = concat!("Asks with `", stringify!($method), "`.")]
        #[track_caller]
        pub fn $name(&self, path: &str) -> TestRequest {
            self.request(Method::$method, path)
        }
    )*};
}

impl TestApp {
    pub(crate) fn new(router: Router, max_body: usize) -> Self {
        Self { router: Arc::new(router), max_body }
    }

    methods! {
        get GET;
        post POST;
        put PUT;
        patch PATCH;
        delete DELETE;
        head HEAD;
        options OPTIONS;
    }

    /// Asks with any method.
    ///
    /// # Panics
    /// When the path is not one.
    #[track_caller]
    pub fn request(&self, method: Method, path: &str) -> TestRequest {
        let mut req = Request::new(Body::empty());
        *req.method_mut() = method;
        *req.uri_mut() = path.parse::<Uri>().unwrap_or_else(|e| panic!("{path:?}: {e}"));
        TestRequest { app: self.clone(), req, peer: SocketAddr::from(([127, 0, 0, 1], 50_000)) }
    }

    /// Asks with a request of your own, and gives the answer unread.
    pub async fn send(&self, req: Request) -> Response {
        self.router.answer(req, Arc::default()).await
    }
}

/// A request that is sent when you `.await` it.
#[must_use = "it is sent when you .await it"]
pub struct TestRequest {
    app: TestApp,
    req: Request,
    peer: SocketAddr,
}

impl TestRequest {
    /// Adds a header.
    ///
    /// # Panics
    /// When the name or value cannot be one.
    #[track_caller]
    pub fn header(mut self, name: &str, value: impl AsRef<str>) -> Self {
        let value = value.as_ref();
        let name: HeaderName = name.parse().unwrap_or_else(|e| panic!("{name:?}: {e}"));
        let value = HeaderValue::from_str(value).unwrap_or_else(|e| panic!("{value:?}: {e}"));
        self.req.headers_mut().append(name, value);
        self
    }

    /// Sends JSON.
    ///
    /// # Panics
    /// When the value cannot be JSON.
    #[track_caller]
    pub fn json(self, value: &impl Serialize) -> Self {
        let body = serde_json::to_vec(value).unwrap_or_else(|e| panic!("not JSON: {e}"));
        self.typed("application/json").body(body)
    }

    /// Sends a form.
    ///
    /// # Panics
    /// When the value cannot be a form.
    #[track_caller]
    pub fn form(self, value: &impl Serialize) -> Self {
        let body = serde_urlencoded::to_string(value).unwrap_or_else(|e| panic!("no form: {e}"));
        self.typed("application/x-www-form-urlencoded").body(body)
    }

    fn typed(mut self, kind: &'static str) -> Self {
        self.req.headers_mut().insert(header::CONTENT_TYPE, HeaderValue::from_static(kind));
        self
    }

    /// Sends this body.
    pub fn body(mut self, body: impl Into<Body>) -> Self {
        *self.req.body_mut() = body.into();
        self
    }

    /// Comes from this address.
    pub fn from(mut self, peer: SocketAddr) -> Self {
        self.peer = peer;
        self
    }
}

impl IntoFuture for TestRequest {
    type Output = Reply;
    type IntoFuture = Pin<Box<dyn Future<Output = Reply> + Send>>;

    fn into_future(self) -> Self::IntoFuture {
        Box::pin(async move {
            let head = self.req.method() == Method::HEAD;
            let (parts, body) = self.req.into_parts();
            // The same limit as with a port.
            let body = match body.bytes(usize::MAX).await {
                Ok(bytes) if bytes.len() <= self.app.max_body => Body::from(bytes),
                Ok(_) => {
                    let answer = crate::IntoResponse::into_response(crate::body::too_large());
                    return Reply::read(answer, false).await;
                }
                Err(error) => Body::stream(futures_util::stream::iter([Err::<Bytes, _>(error)])),
            };
            let req = Request::from_parts(parts, body);
            let connection = Connection { peer: Some(self.peer), ..Connection::default() };
            Reply::read(self.app.router.answer(req, Arc::new(connection)).await, head).await
        })
    }
}

/// An answer, read to its end.
pub struct Reply {
    parts: http::response::Parts,
    body: Bytes,
    error: Option<Error>,
}

impl Reply {
    async fn read(answer: Response, head: bool) -> Self {
        let (parts, body) = answer.into_parts();
        if head {
            return Self { parts, body: Bytes::new(), error: None };
        }
        match body.bytes(usize::MAX).await {
            Ok(body) => Self { parts, body, error: None },
            Err(error) => Self { parts, body: Bytes::new(), error: Some(error) },
        }
    }

    /// The status. It can be compared with a number.
    pub fn status(&self) -> StatusCode {
        self.parts.status
    }

    /// A header, when it is there and is text.
    pub fn header(&self, name: &str) -> Option<&str> {
        self.parts.headers.get(name)?.to_str().ok()
    }

    /// Every header.
    pub fn headers(&self) -> &http::HeaderMap {
        &self.parts.headers
    }

    /// The body.
    pub fn bytes(&self) -> &Bytes {
        &self.body
    }

    /// The body as text.
    pub fn text(&self) -> String {
        String::from_utf8_lossy(&self.body).into_owned()
    }

    /// The body as JSON.
    ///
    /// # Panics
    /// When it is not, and shows what it is.
    #[track_caller]
    pub fn json<T: DeserializeOwned>(&self) -> T {
        serde_json::from_slice(&self.body).unwrap_or_else(|e| panic!("{e}\n{self:?}"))
    }

    /// Why the body ended early, if it did.
    pub fn error(&self) -> Option<&Error> {
        self.error.as_ref()
    }
}

impl fmt::Debug for Reply {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.parts.status, self.text())
    }
}
