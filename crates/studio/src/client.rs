//! Someone in Studio, and what they may reach through it.
//!
//! Every page's code is given a [`Studio`]. It asks the project's own API through the router inside this program, as the person who is signed in, so the
//! checks, the audit log and the error messages are the very ones a request from outside meets.

use std::sync::Arc;

use axum::body::{Body, to_bytes};
use axum::extract::Request;
use axum::http::{HeaderMap, Method, header};
use axum::response::Response;
use kernel::{App, Ctx, Error, Result};
use serde_json::Value;
use tower::ServiceExt;

/// The largest answer of the project's API that is held in memory for Studio.
const LARGEST: usize = 32 << 20;

/// Someone in Studio: the project they are in and who they are. Cheap to copy; a batch of questions gives each its own.
#[derive(Clone)]
pub struct Studio {
    pub app: Arc<App>,
    pub ctx: Ctx,
}
impl Studio {
    /// A connection to the database, as the server itself.
    pub async fn db(&self) -> Result<deadpool_postgres::Object> {
        self.app.db().await
    }
    /// The first column of every row, which the SQL made JSON.
    pub async fn rows(
        &self,
        sql: &str,
        with: &[&(dyn tokio_postgres::types::ToSql + Sync)],
    ) -> Result<Vec<Value>> {
        Ok(self
            .db()
            .await?
            .query(sql, with)
            .await?
            .iter()
            .map(|r| r.get(0))
            .collect())
    }
    /// The first column of the one row there may be.
    pub async fn row(
        &self,
        sql: &str,
        with: &[&(dyn tokio_postgres::types::ToSql + Sync)],
    ) -> Result<Option<Value>> {
        Ok(self
            .db()
            .await?
            .query_opt(sql, with)
            .await?
            .map(|r| r.get(0)))
    }
    /// The address the project is reached at from outside, without a slash at its end.
    pub fn url(&self) -> &str {
        &self.app.settings.public_url
    }
    /// Writes a change in the audit log, in the name of whoever is in Studio.
    pub async fn audit(&self, action: &str, target: &str, details: Value) -> Result<()> {
        kernel::app::audit(&self.db().await?, &self.ctx, action, target, details).await
    }

    /// Asks the project's own API, as whoever is in Studio. It never leaves this program.
    pub async fn send(
        &self,
        method: Method,
        path: &str,
        headers: HeaderMap,
        body: Body,
    ) -> Result<Response> {
        let router = self
            .app
            .router
            .get()
            .cloned()
            .ok_or_else(|| Error::unavailable("The project is still starting."))?;
        let mut request = Request::builder()
            .method(&method)
            .uri(path)
            .body(body)
            .map_err(Error::internal)?;
        *request.headers_mut() = headers;
        request.extensions_mut().insert(Ctx {
            method: method.to_string(),
            path: path.split('?').next().unwrap_or(path).to_owned(),
            ..self.ctx.clone()
        });
        Ok(router
            .oneshot(request)
            .await
            .unwrap_or_else(|never| match never {}))
    }
    /// The same with JSON, and an error when it is refused. The error is the one that part gave, with its words and its details.
    pub async fn ask(&self, method: &str, path: &str, body: Option<Value>) -> Result<Value> {
        let mut headers = HeaderMap::new();
        headers.insert(
            header::CONTENT_TYPE,
            http::HeaderValue::from_static("application/json"),
        );
        let body = body.map_or_else(Body::empty, |b| Body::from(b.to_string()));
        let answer = self
            .send(
                method.parse().map_err(Error::internal)?,
                path,
                headers,
                body,
            )
            .await?;
        let status = answer.status();
        let bytes = to_bytes(answer.into_body(), LARGEST)
            .await
            .map_err(Error::internal)?;
        let value: Value = if bytes.is_empty() {
            Value::Null
        } else {
            serde_json::from_slice(&bytes).unwrap_or(Value::Null)
        };
        if status.is_success() {
            return Ok(value);
        }
        let mut error = Error::new(
            status,
            known(value["error"].as_str().unwrap_or_default()),
            value["message"].as_str().map_or_else(
                || String::from_utf8_lossy(&bytes[..bytes.len().min(300)]).into_owned(),
                str::to_owned,
            ),
        );
        error.details = value.get("details").cloned();
        Err(error)
    }
    /// Reads an address of the project's API.
    pub async fn get(&self, path: &str) -> Result<Value> {
        self.ask("GET", path, None).await
    }
    /// Every page of a list, 200 at a time and at most 50 of them.
    pub async fn all(&self, path: &str) -> Result<Vec<Value>> {
        let (mut found, joiner) = (Vec::new(), if path.contains('?') { '&' } else { '?' });
        for page in 1..=50 {
            let mut answer = self
                .get(&format!("{path}{joiner}page={page}&per_page=200"))
                .await?;
            let data = match answer["data"].take() {
                Value::Array(data) => data,
                _ => break,
            };
            let n = data.len();
            found.extend(data);
            if n < 200 {
                break;
            }
        }
        Ok(found)
    }
}

/// The codes Studio looks at; the rest of a refusal is in its words.
fn known(code: &str) -> &'static str {
    [
        "already_exists",
        "in_use",
        "not_found",
        "validation_failed",
        "sql_error",
        "unknown_field",
        "not_here_yet",
        "email_taken",
        "conflict",
        "forbidden",
        "try_again",
        "too_slow",
        "invalid_request",
    ]
    .into_iter()
    .find(|k| *k == code)
    .unwrap_or("refused")
}
