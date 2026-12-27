//! What happens around a handler: each layer sees the request first and the answer last.

use crate::{Error, IntoResponse, Request, Response, handler::Endpoint};
use futures_util::FutureExt;
use std::{panic::AssertUnwindSafe, pin::Pin, sync::Arc};

pub(crate) type Answering<'a> = Pin<Box<dyn Future<Output = Response> + Send + 'a>>;

/// Something around a handler. Every `async fn(Request, Next) -> impl IntoResponse` is one:
///
/// ```
/// use ax1s_http::{Axis, Error, Next, Request, RequestExt, Response, Result, get, options};
///
/// async fn with_key(req: Request, next: Next) -> Result<Response> {
///     if req.header("x-key") != Some("open") {
///         return Err(Error::unauthorized("Send your key."));
///     }
///     Ok(next.run(req).await)
/// }
///
/// let app = Axis::new(options! {
///     routes: [get("/", async || "Hello")],
///     wrap: [with_key],
/// });
/// ```
#[diagnostic::on_unimplemented(
    message = "`{Self}` cannot wrap an app",
    note = "write `async fn(Request, Next) -> impl IntoResponse`, or implement `Middleware`"
)]
pub trait Middleware: Send + Sync + 'static {
    /// Looks at the request, goes on with `next.run(req)` or not, and gives the answer.
    fn call(&self, req: Request, next: Next) -> impl Future<Output = Response> + Send;
}

impl<F, Later, Answer> Middleware for F
where
    F: Fn(Request, Next) -> Later + Send + Sync + 'static,
    Later: Future<Output = Answer> + Send,
    Answer: IntoResponse,
{
    async fn call(&self, req: Request, next: Next) -> Response {
        self(req, next).await.into_response()
    }
}

/// A [`Middleware`] whose type is forgotten.
pub(crate) trait Layer: Send + Sync {
    fn call(&self, req: Request, next: Next) -> Answering<'_>;
}

impl<M: Middleware> Layer for M {
    fn call(&self, req: Request, next: Next) -> Answering<'_> {
        Box::pin(Middleware::call(self, req, next))
    }
}

/// Everything a request to one route goes through. Made once, when the app starts.
pub(crate) struct Chain {
    pub layers: Vec<Arc<dyn Layer>>,
    pub end: Arc<dyn Endpoint>,
}

/// The rest of the way to the handler.
pub struct Next {
    chain: Arc<Chain>,
    at: usize,
}

impl Next {
    pub(crate) fn new(chain: Arc<Chain>) -> Self {
        Self { chain, at: 0 }
    }

    /// Goes on, and gives the answer.
    pub async fn run(mut self, req: Request) -> Response {
        let chain = self.chain.clone();
        match chain.layers.get(self.at) {
            Some(layer) => {
                self.at += 1;
                layer.call(req, self).await
            }
            // A panic in a handler is that request's trouble, and not the connection's. It is caught
            // here, so that the layers still see an answer.
            None => calm(chain.end.call(req)).await,
        }
    }
}

/// The answer, or a 500 when making it panicked.
pub(crate) async fn calm(answer: impl Future<Output = Response>) -> Response {
    AssertUnwindSafe(answer)
        .catch_unwind()
        .await
        .unwrap_or_else(|_| Error::internal("A handler panicked.").into_response())
}
