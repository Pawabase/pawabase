//! One line for every request.

use crate::ReqId;
use ax1s_http::{Method, Middleware, Next, Request, RequestExt, Response};
use std::time::Instant;
use tracing::{Instrument, debug, error, field::Empty, info, info_span, warn};

/// Logs every request with `tracing`: method, path, route, status, milliseconds and request id.
///
/// Answers from 500 on and panics are errors, from 400 on warnings, and the rest is info. A caller
/// who goes away before the answer is logged at debug. The query is left out, because secrets are sometimes
/// in it.
///
/// Whatever your handlers log is inside a span named `request`, which has the id too.
///
/// ```
/// # use ax1s_http::App; use ax1s_middleware::{Log, RequestId};
/// let app = App::new().wrap(RequestId::new()).wrap(Log::new().skip("/health"));
/// ```
#[derive(Debug, Clone, Default)]
pub struct Log {
    skipped: Vec<String>,
}

impl Log {
    /// Logs everything.
    pub fn new() -> Self {
        Self::default()
    }

    /// Does not log this path, unless something breaks there. For what is asked every few seconds.
    pub fn skip(mut self, path: impl Into<String>) -> Self {
        self.skipped.push(path.into());
        self
    }
}

/// Logs when it is dropped, because a caller who goes away only drops the work.
struct Line {
    method: Method,
    path: String,
    route: Option<String>,
    id: Option<ReqId>,
    start: Instant,
    skipped: bool,
    status: Option<u16>,
}

impl Middleware for Log {
    async fn call(&self, req: Request, next: Next) -> Response {
        let path = req.uri().path().to_owned();
        let mut line = Line {
            method: req.method().clone(),
            route: req.route().map(Into::into),
            id: req.extensions().get::<ReqId>().cloned(),
            start: Instant::now(),
            skipped: self.skipped.contains(&path),
            status: None,
            path,
        };
        let span = info_span!("request", id = Empty, method = %line.method, path = line.path);
        if let Some(id) = &line.id {
            span.record("id", tracing::field::display(id));
        }
        let response = next.run(req).instrument(span).await;
        line.status = Some(response.status().as_u16());
        response
    }
}

impl Drop for Line {
    fn drop(&mut self) {
        let Self {
            method,
            path,
            route,
            status,
            ..
        } = self;
        let ms = self.start.elapsed().as_micros() as f64 / 1000.0;
        let (id, route) = (self.id.as_deref(), route.as_deref());
        match *status {
            None if std::thread::panicking() => {
                error!(%method, path, route, status = 500, ms, id, "the handler panicked");
            }
            Some(status @ 500..) => error!(%method, path, route, status, ms, id, "request"),
            _ if self.skipped => {}
            Some(status @ 400..) => warn!(%method, path, route, status, ms, id, "request"),
            Some(status) => info!(%method, path, route, status, ms, id, "request"),
            None => debug!(%method, path, route, ms, id, "the caller went away"),
        }
    }
}
