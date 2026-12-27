//! What a function is given.

use crate::engine::Caller;
use bytes::Bytes;
use serde_json::Value;

/// One call, in the words of a request, and what started it.
pub struct Given {
    pub method: String,
    pub headers: Vec<(String, String)>,
    pub body: Bytes,
    /// What comes after the function's name: `/42`, with its query.
    pub path: String,
    pub query: Option<String>,
    pub caller: Option<Caller>,
    pub ip: String,
    pub agent: Option<String>,
    pub trigger: Value,
    pub event: Option<Value>,
    pub depth: i32,
    /// Nobody waits: a process that has to start first is waited for.
    pub patient: bool,
}
impl Given {
    /// A call that only has data.
    pub fn json(body: &Value, trigger: Value) -> Self {
        Self {
            method: "POST".into(),
            headers: vec![("content-type".into(), "application/json".into())],
            body: body.to_string().into(),
            path: String::new(),
            query: None,
            caller: None,
            ip: String::new(),
            agent: None,
            trigger,
            event: None,
            depth: 0,
            patient: false,
        }
    }
}
