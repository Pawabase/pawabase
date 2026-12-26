//! What happens while a request is answered: its timed steps, the lines written, the statements run. Gathered in memory; the request log writes it down.

use std::{collections::HashMap, future::Future, sync::{Arc, LazyLock, Mutex}, time::Instant};
use chrono::{DateTime, Utc};
use serde_json::{Value, json};

/// More than this in a second is not kept: a log must not fill the memory.
const MOST_LINES: usize = 10_000;
const MOST_SPANS: usize = 200;
/// A statement that took this long is a line of its own.
pub const SLOW_MS: f64 = 20.0;

pub struct Line { pub ts: DateTime<Utc>, pub source: String, pub level: &'static str, pub message: String, pub request: Option<String>, pub user: Option<String>, pub action: Option<String>, pub fields: Value }
#[derive(Default)] struct Held { lines: Vec<Line>, counts: HashMap<(&'static str, &'static str), f64> }
static HELD: LazyLock<Mutex<Held>> = LazyLock::new(Mutex::default);
fn held() -> std::sync::MutexGuard<'static, Held> { HELD.lock().unwrap_or_else(|e| e.into_inner()) }

pub struct Here { request: String, began: Instant, spans: Mutex<Vec<Value>> }
tokio::task_local! { static HERE: Arc<Here>; }
impl Here {
    pub fn new(request: &str) -> Arc<Self> { Arc::new(Self { request: request.into(), began: Instant::now(), spans: Mutex::default() }) }
    pub fn within<F: Future>(self: Arc<Self>, work: F) -> impl Future<Output = F::Output> { HERE.scope(self, work) }
    pub fn spans(&self) -> Vec<Value> { std::mem::take(&mut *self.spans.lock().unwrap_or_else(|e| e.into_inner())) }
}
pub fn request() -> Option<String> { HERE.try_with(|h| h.request.clone()).ok() }

/// A step of the request being answered now, if there is one.
pub fn span(kind: &str, name: &str, began: Instant, ok: bool) {
    let _ = HERE.try_with(|h| {
        let mut spans = h.spans.lock().unwrap_or_else(|e| e.into_inner());
        if spans.len() >= MOST_SPANS { return; }
        let id = spans.len() + 1;
        spans.push(json!({"id": id, "parent": null, "kind": kind, "name": name.chars().take(2000).collect::<String>(), "start_ms": began.saturating_duration_since(h.began).as_secs_f64() * 1000.0, "duration_ms": began.elapsed().as_secs_f64() * 1000.0, "status": if ok { "ok" } else { "error" }}));
    });
}
pub fn say(line: Line) {
    let line = Line { request: line.request.or_else(request), message: line.message.replace('\0', "").chars().take(8000).collect(), ..line };
    let mut held = held();
    if held.lines.len() < MOST_LINES { held.lines.push(line); }
}
pub fn line(source: &str, level: &'static str, message: impl Into<String>) -> Line { Line { ts: Utc::now(), source: source.into(), level, message: message.into(), request: None, user: None, action: None, fields: Value::Null } }
/// Adds to a number that is written down with the others.
pub fn count(source: &'static str, name: &'static str, n: f64) { *held().counts.entry((source, name)).or_default() += n; }
/// A statement that ran for `source`.
pub fn query(source: &'static str, sql: &str, began: Instant, rows: Option<usize>, ok: bool) {
    let ms = began.elapsed().as_secs_f64() * 1000.0;
    { let mut held = held(); *held.counts.entry((source, "db_queries")).or_default() += 1.0; *held.counts.entry((source, "db_query_ms")).or_default() += ms; }
    span("db", sql, began, ok);
    if ms >= SLOW_MS || !ok { say(Line { action: Some("db.query".into()), fields: json!({"service": source, "duration_ms": ms, "rows": rows}), ..line(source, if ok { "info" } else { "error" }, sql) }); }
}
pub fn take() -> (Vec<Line>, HashMap<(&'static str, &'static str), f64>) { let held = std::mem::take(&mut *held()); (held.lines, held.counts) }
