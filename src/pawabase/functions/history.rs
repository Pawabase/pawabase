//! Calls someone waited for, written down a moment later and many at a time, so no call waits for
//! it.

use std::sync::Arc;
use std::time::Duration;

use crate::engine::App;
use chrono::{DateTime, Utc};
use serde_json::Value;
use tokio::sync::mpsc;

use crate::functions::execution::Answer;
use crate::functions::state::Function;

/// How many may wait to be written. When the database cannot keep up more are not written down: the calls matter more.
const WAITING: usize = 20_000;

/// How many are written in one statement.
const AT_ONCE: usize = 500;

/// One call, as it is written down.
pub struct Record {
    pub id: String,
    pub function: String,
    pub version: i32,
    pub method: String,
    pub path: String,
    pub actor: Option<String>,
    pub status: i32,
    pub failed: bool,
    pub ms: i32,
    pub error: Option<String>,
    pub logs: Option<Value>,
    pub at: DateTime<Utc>,
}
/// Where calls are handed over to be written.
pub struct Recorder(mpsc::Sender<Record>);

impl Recorder {
    /// The recorder, and the other end for [`write`].
    pub fn new() -> (Self, mpsc::Receiver<Record>) {
        let (tell, told) = mpsc::channel(WAITING);
        (Self(tell), told)
    }
    /// Hands one call over. Never waits.
    pub fn add(
        &self,
        function: &Function,
        method: &str,
        path: &str,
        actor: Option<&str>,
        answer: &Answer,
    ) {
        let _ = self.0.try_send(Record {
            id: crate::engine::id(),
            function: function.name.clone(),
            version: function.version,
            method: method.into(),
            path: short(path, 500),
            actor: actor.map(Into::into),
            status: answer.status.into(),
            failed: answer.again,
            ms: answer.ms,
            error: answer.error.as_deref().map(|e| short(e, 2000)),
            logs: Some(clean(answer.logs.clone()))
                .filter(|l| l.as_array().is_some_and(|l| !l.is_empty())),
            at: Utc::now(),
        });
    }
}

/// At most `most` characters of a text, without the zero character Postgres refuses.
fn short(text: &str, most: usize) -> String {
    text.chars().filter(|c| *c != '\0').take(most).collect()
}
/// Postgres keeps no zero character in JSON.
pub fn clean(value: Value) -> Value {
    match value {
        Value::String(text) if text.contains('\0') => Value::String(text.replace('\0', "")),
        Value::Array(list) => list.into_iter().map(clean).collect(),
        Value::Object(map) => {
            map.into_iter().map(|(key, value)| (key.replace('\0', ""), clean(value))).collect()
        }
        other => other,
    }
}

/// Writes what is handed over, for as long as the server runs. A batch the database will not take
/// is tried three times and then dropped.
pub async fn write(app: Arc<App>, mut told: mpsc::Receiver<Record>) {
    let mut batch = Vec::with_capacity(AT_ONCE);
    while told.recv_many(&mut batch, AT_ONCE).await > 0 {
        for wait in [0u64, 1, 5] {
            tokio::time::sleep(Duration::from_secs(wait)).await;
            match insert(&app, &batch).await {
                Ok(()) => break,
                Err(error) => {
                    tracing::warn!(error = %error, calls = batch.len(), "calls could not be written down")
                }
            }
        }
        batch.clear();
        tokio::time::sleep(Duration::from_millis(250)).await;
    }
}

/// Writes one batch.
async fn insert(app: &App, batch: &[Record]) -> crate::engine::Result<()> {
    macro_rules! column {
        ($get:expr) => {
            batch.iter().map($get).collect::<Vec<_>>()
        };
    }
    let client = app.db().await?;
    let sql = client
        .prepare_cached(
            "INSERT INTO fn.calls (id, function, version, method, path, \
             actor, status, failed, ms, error, logs, at)
        SELECT * FROM unnest($1::text[], $2::text[], $3::int[], $4::text[], $5::text[], \
             $6::text[], $7::int[], $8::bool[], $9::int[], $10::text[], $11::jsonb[], \
             $12::timestamptz[]) ON CONFLICT DO NOTHING",
        )
        .await?;
    client
        .execute(
            &sql,
            &[
                &column!(|r| &r.id),
                &column!(|r| &r.function),
                &column!(|r| r.version),
                &column!(|r| &r.method),
                &column!(|r| &r.path),
                &column!(|r| &r.actor),
                &column!(|r| r.status),
                &column!(|r| r.failed),
                &column!(|r| r.ms),
                &column!(|r| &r.error),
                &column!(|r| &r.logs),
                &column!(|r| r.at),
            ],
        )
        .await?;
    Ok(())
}
