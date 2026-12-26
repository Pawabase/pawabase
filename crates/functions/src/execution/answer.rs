//! What came back from a function.

use std::time::Duration;

use axum::http::StatusCode;
use base64::Engine;
use base64::engine::general_purpose::STANDARD as B64;
use bytes::Bytes;
use kernel::App;
use serde_json::{Value, json};

use crate::runtime::{Failure, Reply};
use crate::state::Function;
use crate::wire;

/// A function's answer, or ours in its place when it gave none.
pub struct Answer {
    pub status: u16,
    pub headers: Vec<(String, Vec<u8>)>,
    pub body: Bytes,
    pub logs: Value,
    pub error: Option<String>,
    pub ms: i32,
    /// Trying again may help: it threw, ran out of time or was ended.
    pub again: bool,
}
impl Answer {
    /// Our own answer. `why` is only for whoever looks at the logs.
    pub fn refused(
        status: StatusCode,
        code: &str,
        message: &str,
        why: Option<String>,
        ms: i32,
    ) -> Self {
        let body = json!({"error": code, "message": message})
            .to_string()
            .into();
        let why = why.map_or_else(|| message.to_owned(), |why| format!("{message} ({why})"));
        Self {
            status: status.as_u16(),
            headers: vec![("content-type".into(), b"application/json".to_vec())],
            body,
            logs: json!([{"level": "error", "message": why}]),
            error: Some(why),
            ms,
            again: true,
        }
    }
    /// The answer as text.
    pub fn text(&self) -> String {
        String::from_utf8_lossy(&self.body).into_owned()
    }
    /// The answer as data: JSON when it is that, or its text.
    pub fn data(&self) -> Value {
        if self.body.is_empty() {
            Value::Null
        } else {
            serde_json::from_slice(&self.body).unwrap_or_else(|_| self.text().into())
        }
    }
}

impl Answer {
    /// Reads what the function answered, and what it logged on the way.
    pub fn read(reply: Reply, ms: i32) -> Self {
        let words = |name: &str| {
            reply
                .headers
                .get(name)
                .and_then(|v| B64.decode(v.as_bytes()).ok())
                .and_then(|raw| serde_json::from_slice::<Vec<(String, String)>>(&raw).ok())
        };
        let logs = words(wire::LOGS).unwrap_or_default();
        let threw = reply.headers.contains_key(wire::FAILED);
        let last = logs
            .iter()
            .rev()
            .find(|(level, _)| level == "error")
            .map(|(_, text)| text.clone());
        let error = if threw {
            Some(last.unwrap_or_else(|| "The function failed.".into()))
        } else if reply.status >= 500 {
            Some(last.unwrap_or_else(|| format!("It answered {}.", reply.status)))
        } else {
            None
        };
        Self {
            status: reply.status,
            body: reply.body,
            ms,
            again: threw || reply.status >= 500,
            error,
            headers: reply
                .headers
                .iter()
                .filter(|(name, _)| {
                    !wire::is_hop(name.as_str())
                        && ![wire::LOGS, wire::FAILED, wire::ENDED].contains(&name.as_str())
                })
                .map(|(name, value)| (name.to_string(), value.as_bytes().to_vec()))
                .collect(),
            logs: logs
                .into_iter()
                .map(|(level, message)| json!({"level": level, "message": message}))
                .collect(),
        }
    }
    /// The answer when there is none from the function.
    pub fn missing(
        app: &App,
        function: &Function,
        failure: Failure,
        time: Duration,
        ms: i32,
    ) -> Self {
        match failure {
            Failure::Time => Self::refused(
                StatusCode::GATEWAY_TIMEOUT,
                "function_timeout",
                &format!("The function took longer than {} seconds.", time.as_secs()),
                None,
                ms,
            ),
            Failure::Busy => Self::refused(
                StatusCode::SERVICE_UNAVAILABLE,
                "function_busy",
                "Too many functions are running. Try again in a moment.",
                None,
                ms,
            ),
            Failure::NotStarted => Self::refused(
                StatusCode::SERVICE_UNAVAILABLE,
                "function_not_ready",
                "Functions are starting. Try again in a moment.",
                None,
                ms,
            ),
            Failure::TooLarge => Self::refused(
                StatusCode::BAD_GATEWAY,
                "function_answer_too_large",
                "The function's answer is larger than 8 MB.",
                None,
                ms,
            ),
            Failure::Crashed(why) => {
                tracing::debug!(function = function.name, why, "a sandbox was ended");
                Self::refused(
                    StatusCode::BAD_GATEWAY,
                    "function_crashed",
                    &format!(
                        "The function was ended before it answered. Most often it \
             needed more than {} MB of memory.",
                        app.settings.functions.memory >> 20
                    ),
                    None,
                    ms,
                )
            }
        }
    }
}
