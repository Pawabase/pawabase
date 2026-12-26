//! What functions ask of the project, passed on to Core.

use std::sync::Arc;

use axum::http::{HeaderValue, StatusCode};
use bytes::Bytes;
use sandbox::Host;

use crate::process::Process;
use crate::wire;

/// What functions ask of the project goes to Core.
pub struct Core(pub Arc<Process>);

#[async_trait::async_trait]
impl Host for Core {
    async fn ask(&self, request: http::Request<Bytes>) -> http::Response<Bytes> {
        let (parts, body) = request.into_parts();
        let mut headers = parts.headers;
        for name in ["host", "connection", "transfer-encoding", "content-length"] {
            headers.remove(name);
        }
        if let Ok(word) = HeaderValue::from_str(&self.0.word) {
            headers.insert(wire::WORD, word);
        }
        let url = format!(
            "http://core{}",
            parts.uri.path_and_query().map_or("/", |p| p.as_str())
        );
        let asked = async {
            let reply = self
                .0
                .core
                .request(parts.method, url)
                .headers(headers)
                .body(body)
                .send()
                .await?;
            let mut answer = http::Response::new(Bytes::new());
            *answer.status_mut() = reply.status();
            *answer.headers_mut() = reply.headers().clone();
            for name in ["connection", "transfer-encoding", "content-length"] {
                answer.headers_mut().remove(name);
            }
            *answer.body_mut() = reply.bytes().await?;
            Ok::<_, reqwest::Error>(answer)
        };
        asked.await.unwrap_or_else(|error| {
            tracing::warn!(%error, "a function could not reach the project");
            let mut answer = http::Response::new(Bytes::from_static(
                br#"{"error":"unreachable","message":"The project could not be reached."}"#,
            ));
            *answer.status_mut() = StatusCode::BAD_GATEWAY;
            answer
                .headers_mut()
                .insert("content-type", HeaderValue::from_static("application/json"));
            answer
        })
    }
}
