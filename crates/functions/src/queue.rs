//! Functions that run on their own: put in the kernel's queue here, and run here when their turn comes.

use std::{sync::Arc, time::Duration};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use chrono::{TimeDelta, Utc};
use kernel::{App, Error, Result, jobs::{Handler, Job, Jobs, NewJob, Outcome}};
use serde_json::{Value, json};
use tokio::sync::Notify;
use crate::{history::clean, run::{Given, run}, state::{lock, of}, webhooks::incoming};

const LONGEST_DELAY: f64 = 30.0 * 24.0 * 3600.0;
const MOST_RETRIES: i32 = 20;
const LARGEST: usize = 2 << 20;
/// Of an answer nobody waited for, this much is kept.
const KEPT: usize = 64 << 10;
pub const KIND: &str = "function";

pub struct Ask { pub delay: f64, pub retries: Option<i32>, pub key: Option<String>, pub started_by: &'static str, pub depth: i32 }

/// Puts a run in the queue. With a key that is there already, gives back the run that has it.
pub async fn put(app: &App, function: &str, payload: Value, ask: Ask) -> Result<Value> {
    if !(0.0..=LONGEST_DELAY).contains(&ask.delay) { return Err(Error::invalid("A run can be put off for up to 30 days, in seconds.").code("invalid_delay")); }
    if ask.key.as_ref().is_some_and(|key| key.is_empty() || key.len() > 200) { return Err(Error::invalid("A key has 1 to 200 characters.")); }
    if payload.to_string().len() > LARGEST { return Err(Error::invalid("That is too much to put in the queue: at most 1 MB.").code("too_large")); }
    let job = NewJob {
        started_by: ask.started_by.into(), depth: ask.depth, unique_key: ask.key, due_at: (ask.delay > 0.0).then(|| Utc::now() + TimeDelta::milliseconds((ask.delay * 1000.0) as i64)),
        max_attempts: ask.retries.unwrap_or(4).clamp(0, MOST_RETRIES) + 1, ..NewJob::new(KIND, function, clean(payload))
    };
    let client = app.db().await?;
    if let Some(id) = Jobs::enqueue(&client, &job).await? { app.jobs.wake(); return Ok(json!({"id": id})); }
    let id: Option<String> = client.query_opt("SELECT id FROM pb.jobs WHERE kind = $1 AND target = $2 AND unique_key = $3", &[&KIND, &function, &job.unique_key]).await?.map(|row| row.get(0));
    Ok(json!({"id": id, "already": true}))
}

pub struct Run;
#[async_trait::async_trait]
impl Handler for Run {
    async fn run(&self, app: &Arc<App>, job: &Job) -> Outcome {
        // a server that dies with it every time would run it for ever
        if job.attempt > job.max_attempts { return Outcome { give_up: true, ..Outcome::failed("The server stopped while it ran.") }; }
        match perform(app, job).await {
            Ok(outcome) => outcome,
            Err(error) => Outcome { give_up: error.status == http::StatusCode::NOT_FOUND, ..Outcome::failed(error.message) },
        }
    }
}
/// Takes a run's way to be stopped out again, however it ended.
struct Stoppable<'a>(&'a crate::state::Functions, &'a str);
impl Drop for Stoppable<'_> { fn drop(&mut self) { lock(&self.0.stops).remove(self.1); } }

async fn perform(app: &Arc<App>, job: &Job) -> Result<Outcome> {
    let functions = of(app)?;
    let function = functions.find(app, &job.target).await?;
    let given = given(app, job).await?;
    let stop = Arc::new(Notify::new());
    lock(&functions.stops).insert(job.id.clone(), stop.clone());
    let _stoppable = Stoppable(&functions, &job.id);
    let began = std::time::Instant::now();
    let answer = tokio::select! { answer = run(app, &functions, &function, None, given) => answer?, () = stop.notified() => return Ok(Outcome { give_up: true, ..Outcome::failed("It was cancelled.") }) };
    let body = if answer.body.len() > KEPT { Value::String(format!("{}…", String::from_utf8_lossy(&answer.body[..KEPT]))) } else { answer.data() };
    let error = answer.error.clone().or_else(|| (answer.status >= 400).then(|| format!("It answered {}.", answer.status)));
    let (error, logs) = (error.map(|e| e.replace('\0', "")), clean(answer.logs));
    app.db().await?.execute("INSERT INTO fn.tries (job, status, error, logs, ms) VALUES ($1, $2, $3, $4, $5)", &[&job.id, &i32::from(answer.status), &error, &logs, &(began.elapsed().as_millis() as i32)]).await?;
    // an answer of 4xx is one: the same data will get it again
    Ok(Outcome { ok: error.is_none(), result: Some(clean(json!({"status": answer.status, "body": body}))), logs: Some(logs), error, give_up: !answer.again, again_in: None })
}
/// What the code is given, by what started it.
async fn given(app: &App, job: &Job) -> Result<Given> {
    let payload = &job.payload;
    let trigger = |kind: &str| json!({"kind": kind, "id": job.id, "attempt": job.attempt});
    let mut given = if let Some(event) = payload.get("event") {
        Given { event: Some(event.clone()), ..Given::json(event, trigger("event")) }
    } else if let Some(id) = payload.get("received").and_then(Value::as_str) {
        incoming::given(app, id, trigger("webhook")).await?
    } else if let Some(request) = payload.get("request") {
        let text = |name: &str| request[name].as_str().map(str::to_owned);
        let body = match (request["body"]["text"].as_str(), request["body"]["base64"].as_str()) { (Some(text), _) => text.to_owned().into(), (_, Some(raw)) => B64.decode(raw).unwrap_or_default().into(), _ => Default::default() };
        Given {
            headers: serde_json::from_value(request["headers"].clone()).unwrap_or_default(), body, path: text("path").unwrap_or_default(), query: text("query"), ip: text("ip").unwrap_or_default(),
            caller: serde_json::from_value(payload["caller"].clone()).unwrap_or_default(), ..Given::json(&Value::Null, trigger("queue"))
        }
    } else {
        Given::json(payload.get("data").unwrap_or(&Value::Null), trigger(if payload.get("schedule").is_some() { "schedule" } else { "queue" }))
    };
    given.depth = job.depth;
    given.patient = true;
    Ok(given)
}

/// Runs something in the history again, as it was. `once`: not when it was run again this way already.
pub async fn again(client: &impl deadpool_postgres::GenericClient, kind: &'static str, id: &str, once: bool) -> Result<Option<String>> {
    let row = client.query_opt("SELECT target, payload, event_id, max_attempts, state IN ('waiting', 'running'), started_by FROM pb.jobs WHERE id = $1 AND kind = $2", &[&id, &kind]).await?.ok_or_else(|| Error::not_found("There is nothing like that in the history."))?;
    if row.get(4) { return Err(Error::conflict("It is still waiting or running.").code("not_finished")); }
    let job = NewJob { started_by: row.get(5), event_id: row.get(2), max_attempts: row.get(3), unique_key: once.then(|| format!("replay:{id}")), ..NewJob::new(kind, row.get::<_, String>(0), row.get(1)) };
    let made = Jobs::enqueue(client, &job).await?;
    client.execute("UPDATE pb.jobs SET again_of = $2, by_hand = true WHERE id = $1", &[&made, &id]).await?;
    Ok(made)
}
/// Takes a run out of the queue, or stops it.
pub async fn cancel(app: &App, id: &str, kind: &str) -> Result<()> {
    let done = app.db().await?.execute("UPDATE pb.jobs SET state = 'cancelled', finished_at = now(), locked_until = NULL WHERE id = $1 AND kind = $2 AND state IN ('waiting', 'running')", &[&id, &kind]).await?;
    if done == 0 { return Err(Error::conflict("It is not waiting or running.").code("finished")); }
    app.tell(&format!("functions:stop:{id}")).await
}
/// Ends a run here that was cancelled, on whichever server that was asked.
pub async fn hear_stops(app: Arc<App>) {
    let mut news = app.news.subscribe();
    loop {
        match news.recv().await {
            Ok(word) => if let (Some(id), Ok(functions)) = (word.strip_prefix("functions:stop:"), of(&app)) && let Some(stop) = lock(&functions.stops).get(id) { stop.notify_one(); },
            Err(tokio::sync::broadcast::error::RecvError::Lagged(_)) => tokio::time::sleep(Duration::from_millis(10)).await,
            Err(_) => return,
        }
    }
}
