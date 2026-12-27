//! No request may take forever.

use ax1s_core::{Error, IntoDuration};
use ax1s_http::{IntoResponse, Middleware, Next, Request, Response};
use std::time::Duration;

/// Stops a request that takes too long, and answers with 504.
///
/// What the handler was doing is dropped at its next `.await`. The time runs until the answer
/// begins: a long download or an event stream is not cut off.
///
/// ```
/// # use ax1s_http::options; use ax1s_middleware::Timeout;
/// let options = options! { wrap: [Timeout::new("10s")] };
/// ```
#[derive(Debug, Clone, Copy)]
pub struct Timeout(Duration);

impl Timeout {
    /// Waits this long.
    #[track_caller]
    pub fn new(wait: impl IntoDuration) -> Self {
        Self(wait.into_duration())
    }
}

impl Middleware for Timeout {
    async fn call(&self, req: Request, next: Next) -> Response {
        match tokio::time::timeout(self.0, next.run(req)).await {
            Ok(response) => response,
            Err(_) => Error::timeout("This took too long.").into_response(),
        }
    }
}
