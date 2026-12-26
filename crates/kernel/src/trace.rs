//! What happens while a request is answered: its timed steps, the lines written, the statements
//! run.
//!
//! Every part writes here, and it is only gathered in memory. The request log in `crates/pawabase`
//! takes it away from time to time ([`take`]) and writes it down, so that logging never makes a
//! request wait.
//!
//! A part does not pass on which request it is working for: the program runs each one
//! [within](Here::within) a [`Here`], and a task knows its own.

use std::{
    collections::HashMap,
    future::Future,
    mem,
    sync::{Arc, LazyLock, Mutex, MutexGuard},
    time::Instant,
};

use chrono::{DateTime, Utc};
use serde_json::{Value, json};

/// More than this, until they are taken, is not kept: a log must not fill the memory.
const MOST_LINES: usize = 10_000;
/// The most steps kept of one request.
const MOST_SPANS: usize = 200;
/// The longest name of a step, and the longest message, in characters.
const LONGEST_NAME: usize = 2000;
const LONGEST_MESSAGE: usize = 8000;
/// A statement that took this long is a line of its own.
pub const SLOW_MS: f64 = 20.0;

/// One line of the project's log.
pub struct Line {
    pub ts: DateTime<Utc>,
    /// Which part wrote it.
    pub source: String,
    pub level: &'static str,
    pub message: String,
    /// The request it belongs to. [`say`] fills it in.
    pub request: Option<String>,
    pub user: Option<String>,
    /// What was done, as `thing.done`.
    pub action: Option<String>,
    pub fields: Value,
}

/// Numbers by the part and the name they are counted under.
type Counts = HashMap<(&'static str, &'static str), f64>;

#[derive(Default)]
struct Held {
    lines: Vec<Line>,
    counts: Counts,
}

static HELD: LazyLock<Mutex<Held>> = LazyLock::new(Mutex::default);

fn held() -> MutexGuard<'static, Held> {
    HELD.lock().unwrap_or_else(|error| error.into_inner())
}

tokio::task_local! {
    static HERE: Arc<Here>;
}

/// The request being answered now.
pub struct Here {
    request: String,
    began: Instant,
    spans: Mutex<Vec<Value>>,
}

impl Here {
    pub fn new(request: &str) -> Arc<Self> {
        Arc::new(Self {
            request: request.into(),
            began: Instant::now(),
            spans: Mutex::default(),
        })
    }

    /// Everything `work` says belongs to this request. A task it starts is one of its own and
    /// knows nothing of it, unless it is given this too.
    pub fn within<F: Future>(self: Arc<Self>, work: F) -> impl Future<Output = F::Output> {
        HERE.scope(self, work)
    }

    /// Takes the steps away, as JSON.
    pub fn spans(&self) -> Vec<Value> {
        mem::take(&mut *self.lock())
    }

    fn lock(&self) -> MutexGuard<'_, Vec<Value>> {
        self.spans.lock().unwrap_or_else(|error| error.into_inner())
    }
}

/// The id of the request being answered now, if there is one.
pub fn request() -> Option<String> {
    HERE.try_with(|here| here.request.clone()).ok()
}

/// A step of the request being answered now, if there is one. It ends now.
pub fn span(kind: &str, name: &str, began: Instant, ok: bool) {
    let _ = HERE.try_with(|here| {
        let mut spans = here.lock();
        if spans.len() >= MOST_SPANS {
            return;
        }
        let id = spans.len() + 1;
        let start = began.saturating_duration_since(here.began);
        spans.push(json!({
            "id": id,
            "parent": null,
            "kind": kind,
            "name": name.chars().take(LONGEST_NAME).collect::<String>(),
            "start_ms": start.as_secs_f64() * 1000.0,
            "duration_ms": began.elapsed().as_secs_f64() * 1000.0,
            "status": if ok { "ok" } else { "error" },
        }));
    });
}

/// Writes a line. Begin with [`line`] and add what there is.
pub fn say(line: Line) {
    let line = Line {
        request: line.request.or_else(request),
        // Postgres cannot hold a zero byte in a text.
        message: line
            .message
            .replace('\0', "")
            .chars()
            .take(LONGEST_MESSAGE)
            .collect(),
        ..line
    };
    let mut held = held();
    if held.lines.len() < MOST_LINES {
        held.lines.push(line);
    }
}

pub fn line(source: &str, level: &'static str, message: impl Into<String>) -> Line {
    Line {
        ts: Utc::now(),
        source: source.into(),
        level,
        message: message.into(),
        request: None,
        user: None,
        action: None,
        fields: Value::Null,
    }
}

/// Adds to a number that is written down with the others.
pub fn count(source: &'static str, name: &'static str, n: f64) {
    *held().counts.entry((source, name)).or_default() += n;
}

/// A statement that ran for `source`: counted, a step of the request, and a line when it was slow
/// or failed.
///
/// `sql` is shown in Studio. It has places for values and never the values themselves.
pub fn query(source: &'static str, sql: &str, began: Instant, rows: Option<usize>, ok: bool) {
    let ms = began.elapsed().as_secs_f64() * 1000.0;
    // Both under one lock, so that neither is taken without the other. It has to be let go of
    // before `say`, which takes it again.
    {
        let mut held = held();
        *held.counts.entry((source, "db_queries")).or_default() += 1.0;
        *held.counts.entry((source, "db_query_ms")).or_default() += ms;
    }
    span("db", sql, began, ok);
    if ms >= SLOW_MS || !ok {
        say(Line {
            action: Some("db.query".into()),
            fields: json!({"service": source, "duration_ms": ms, "rows": rows}),
            ..line(source, if ok { "info" } else { "error" }, sql)
        });
    }
}

/// Takes away all that was gathered, to write it down.
pub fn take() -> (Vec<Line>, Counts) {
    let held = mem::take(&mut *held());
    (held.lines, held.counts)
}
