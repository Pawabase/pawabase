//! One reading of a live query: a request to our own address, as whoever asked.

use std::time::Duration;

use axum::{
    body::{Body, to_bytes},
    http::Request,
};
use kernel::{App, Error, Result};
use serde_json::{Value, json};
use tower::ServiceExt;

use crate::live::{group::QueryGroup, registry::Live};

/// The largest answer that is read: 4 MB.
const LARGEST_ANSWER_BYTES: usize = 4 << 20;

/// How long one page may take.
const LONGEST_READING: Duration = Duration::from_secs(20);

impl Live {
    /// The rows and the count as the client takes them: `{"data": [...], "total": n}`.
    pub(crate) async fn evaluate(&self, app: &App, group: &QueryGroup) -> Result<String> {
        let _slot = self.reading.acquire().await.map_err(Error::internal)?;
        let asked = &group.asked;
        let (mut rows, mut total, mut first) = (Vec::new(), Value::Null, None);
        for page in asked.pages() {
            first.get_or_insert((page - 1) * asked.limit);
            let mut answer = tokio::time::timeout(
                LONGEST_READING,
                Self::request(app, group, asked.path(page)?),
            )
            .await
            .map_err(|_| Error::unavailable("The query took too long."))??;
            let Some(Value::Array(some)) = answer.get_mut("data").map(Value::take) else {
                return Err(Error::unavailable("The data could not be read."));
            };
            total = answer.get("total").cloned().unwrap_or_default();
            let last = some.len() < asked.limit as usize;
            rows.extend(some);
            if last {
                break;
            }
        }
        let skip = (asked.offset - first.unwrap_or_default()) as usize;
        Ok(json!({
            "data": rows.into_iter().skip(skip).take(asked.limit as usize).collect::<Vec<_>>(),
            "total": total,
        })
        .to_string())
    }

    /// One request to our own address, as the caller of the group. It passes every check a
    /// request from outside does, but no network.
    async fn request(app: &App, group: &QueryGroup, path: String) -> Result<Value> {
        let router = app
            .router
            .get()
            .ok_or_else(|| Error::unavailable("The data API is not ready yet."))?
            .clone();
        let mut request = Request::get(path)
            .body(Body::empty())
            .map_err(Error::internal)?;
        request.extensions_mut().insert(group.ctx.clone());
        let Ok(response) = router.oneshot(request).await;
        let status = response.status();
        let body = to_bytes(response.into_body(), LARGEST_ANSWER_BYTES)
            .await
            .map_err(|_| {
                Error::invalid(
                    "The answer is too large for a live query. Ask for fewer rows or fields.",
                )
                .code("bad_request")
            })?;
        let answer: Value = serde_json::from_slice(&body).unwrap_or_default();
        if status.is_success() {
            return Ok(answer);
        }
        let code = match status.as_u16() {
            401 | 403 => "forbidden",
            400..=499 => "bad_request",
            _ => "unavailable",
        };
        Err(Error::new(
            status,
            code,
            answer
                .get("message")
                .and_then(Value::as_str)
                .unwrap_or("The data could not be read."),
        ))
    }
}
