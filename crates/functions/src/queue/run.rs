//! Running what is in the queue.

use std::sync::Arc;

use base64::Engine;
use base64::engine::general_purpose::STANDARD as B64;
use kernel::jobs::{Handler, Job, Outcome};
use kernel::{App, Result};
use serde_json::{Value, json};
use tokio::sync::Notify;

use crate::execution::Given;
use crate::execution::run;
use crate::history::clean;
use crate::state::{lock, of};
use crate::webhooks::receiving;

/// Of an answer nobody waited for, this much is kept.
const KEPT: usize = 64 << 10;

/// Runs a function when its turn comes.
pub struct RunFunction;

#[async_trait::async_trait]
impl Handler for RunFunction {
    async fn run(&self, app: &Arc<App>, job: &Job) -> Outcome {
        // a server that dies with it every time would run it for ever
        if job.attempt > job.max_attempts {
            return Outcome {
                give_up: true,
                ..Outcome::failed("The server stopped while it ran.")
            };
        }
        match perform(app, job).await {
            Ok(outcome) => outcome,
            Err(error) => Outcome {
                give_up: error.status == http::StatusCode::NOT_FOUND,
                ..Outcome::failed(error.message)
            },
        }
    }
}

/// Takes a run's way to be stopped out again, however it ended.
struct Stoppable<'a>(&'a crate::state::Functions, &'a str);

impl Drop for Stoppable<'_> {
    fn drop(&mut self) {
        lock(&self.0.stops).remove(self.1);
    }
}
/// Runs one, writes the try down, and says whether it is worth another.
async fn perform(app: &Arc<App>, job: &Job) -> Result<Outcome> {
    let functions = of(app)?;
    let function = functions.find(app, &job.target).await?;
    let read_given = read_given(app, job).await?;
    let stop = Arc::new(Notify::new());
    lock(&functions.stops).insert(job.id.clone(), stop.clone());
    let _stoppable = Stoppable(&functions, &job.id);
    let began = std::time::Instant::now();
    let answer = tokio::select! { answer = run(app, &functions, &function, None, read_given) => answer?, () = stop.notified() => return Ok(Outcome { give_up: true, ..Outcome::failed("It was cancelled.") }) };
    let body = if answer.body.len() > KEPT {
        Value::String(format!(
            "{}…",
            String::from_utf8_lossy(&answer.body[..KEPT])
        ))
    } else {
        answer.data()
    };
    let error = answer
        .error
        .clone()
        .or_else(|| (answer.status >= 400).then(|| format!("It answered {}.", answer.status)));
    let (error, logs) = (error.map(|e| e.replace('\0', "")), clean(answer.logs));
    app.db()
        .await?
        .execute(
            "INSERT INTO fn.tries (job, status, error, logs, ms) VALUES \
             ($1, $2, $3, $4, $5)",
            &[
                &job.id,
                &i32::from(answer.status),
                &error,
                &logs,
                &(began.elapsed().as_millis() as i32),
            ],
        )
        .await?;
    // an answer of 4xx is one: the same data will get it again
    Ok(Outcome {
        ok: error.is_none(),
        result: Some(clean(json!({"status": answer.status, "body": body}))),
        logs: Some(logs),
        error,
        give_up: !answer.again,
        again_in: None,
    })
}

/// What the code is given, by what started it.
async fn read_given(app: &App, job: &Job) -> Result<Given> {
    let payload = &job.payload;
    let trigger = |kind: &str| json!({"kind": kind, "id": job.id, "attempt": job.attempt});
    let mut read_given = if let Some(event) = payload.get("event") {
        Given {
            event: Some(event.clone()),
            ..Given::json(event, trigger("event"))
        }
    } else if let Some(id) = payload.get("received").and_then(Value::as_str) {
        receiving::given(app, id, trigger("webhook")).await?
    } else if let Some(request) = payload.get("request") {
        let text = |name: &str| request[name].as_str().map(str::to_owned);
        let body = match (
            request["body"]["text"].as_str(),
            request["body"]["base64"].as_str(),
        ) {
            (Some(text), _) => text.to_owned().into(),
            (_, Some(raw)) => B64.decode(raw).unwrap_or_default().into(),
            _ => Default::default(),
        };
        Given {
            headers: serde_json::from_value(request["headers"].clone()).unwrap_or_default(),
            body,
            path: text("path").unwrap_or_default(),
            query: text("query"),
            ip: text("ip").unwrap_or_default(),
            caller: serde_json::from_value(payload["caller"].clone()).unwrap_or_default(),
            ..Given::json(&Value::Null, trigger("queue"))
        }
    } else {
        Given::json(
            payload.get("data").unwrap_or(&Value::Null),
            trigger(if payload.get("schedule").is_some() {
                "schedule"
            } else {
                "queue"
            }),
        )
    };
    read_given.depth = job.depth;
    read_given.patient = true;
    Ok(read_given)
}
