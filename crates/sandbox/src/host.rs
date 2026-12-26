//! What a running function may ask of the project, and how those requests are caught.

use std::sync::Arc;

use bytes::Bytes;
use http_body_util::{BodyExt, Full, Limited};
use spin_factor_outbound_http::intercept::{
    InterceptOutcome, InterceptRequest, OutboundHttpInterceptor,
};
use wasmtime_wasi_http::p2::{HttpResult, bindings::http::types::ErrorCode};

/// Where a function finds the project. Requests to it are answered by [`Host`] and never touch the
/// network.
pub const INTERNAL: &str = "pawabase.internal";
/// The largest request a function may make to the project, in bytes.
const LARGEST_REQUEST: usize = 32 << 20;

/// Answers what a function asks of the project.
///
/// Each call brings its own, so it knows which call is asking and on whose behalf.
#[async_trait::async_trait]
pub trait Host: Send + Sync + 'static {
    async fn ask(&self, request: http::Request<Bytes>) -> http::Response<Bytes>;
}

/// Stands between a function and the network.
///
/// Requests for [`INTERNAL`] go to the [`Host`]. Everything else goes out, where Spin keeps it away
/// from private networks.
pub(crate) struct Interceptor(pub(crate) Arc<dyn Host>);

#[async_trait::async_trait]
impl OutboundHttpInterceptor for Interceptor {
    async fn intercept(&self, request: InterceptRequest) -> HttpResult<InterceptOutcome> {
        // `Pawabase.Internal.` is the same name, written differently.
        if !request
            .uri()
            .host()
            .is_some_and(|host| host.trim_end_matches('.').eq_ignore_ascii_case(INTERNAL))
        {
            return Ok(InterceptOutcome::Continue(request));
        }
        let (parts, body) = request.into_hyper_request().into_parts();
        let body = Limited::new(body, LARGEST_REQUEST)
            .collect()
            .await
            .map_err(|_| ErrorCode::HttpRequestBodySize(None))?
            .to_bytes();
        let answer = self.0.ask(http::Request::from_parts(parts, body)).await;
        Ok(InterceptOutcome::Complete(answer.map(|body| {
            Full::new(body)
                .map_err(|never| match never {})
                .boxed_unsync()
        })))
    }
}
