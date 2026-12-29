//! Doing what a plan says, a bit at a time.
//!
//! A job works for a few minutes at most, so a move is a list of steps, and each knows how far it
//! is. When the time is up, or the server stops, the next job goes on from there.

mod files;
mod people;
mod rows;
mod settings;
mod tables;

use std::{
    sync::Arc,
    time::{Duration, Instant},
};

use ax1s_db::{Db, Record, sql};
use serde_json::{Map, Value, json};

use super::{plan::Plan, purpose, source::Keys};
use crate::engine::{
    App, Ctx, Error, Result,
    caller::Credential,
    jobs::{Handler, Job, Jobs, NewJob, Outcome},
};
use crate::studio::client::Studio;

pub use tables::try_out;

pub const QUEUE: &str = "import";
/// How long one job goes on. Well under the time after which it would be stopped.
const TURN: Duration = Duration::from_secs(150);

/// The job that goes on with a move.
pub fn job(id: &str) -> NewJob {
    NewJob { max_attempts: 3, ..NewJob::new(QUEUE, id, json!({})) }
}

/// A move that is being done.
struct Move {
    id: String,
    plan: Plan,
    keys: Keys,
    source: Db,
    studio: Studio,
    /// How far the step is, in its own words.
    place: Value,
    progress: Map<String, Value>,
    results: Value,
    until: Instant,
}

/// What a bit of work came to.
#[derive(PartialEq)]
enum Went {
    /// There is more of this step.
    On,
    Done,
}

#[derive(Clone, Copy)]
enum Step {
    Tables,
    People,
    Rows(usize),
    /// Links and indexes, when the rows are in.
    Finish,
    Files(usize),
    Settings,
}

fn steps(plan: &Plan, parts: &[String], files: bool) -> Vec<Step> {
    let wants = |part: &str| parts.iter().any(|one| one == part);
    let mut steps = Vec::new();
    if wants("definitions") {
        steps.push(Step::Tables);
    }
    if wants("users") {
        steps.push(Step::People);
    }
    if wants("data") {
        steps.extend((0..plan.tables.len()).map(Step::Rows));
    }
    steps.push(Step::Finish);
    if wants("files") && files {
        steps.extend((0..plan.buckets.len()).map(Step::Files));
    }
    if wants("settings") {
        steps.push(Step::Settings);
    }
    steps
}

pub struct Mover;

#[async_trait::async_trait]
impl Handler for Mover {
    async fn run(&self, app: &Arc<App>, job: &Job) -> Outcome {
        // right after a start the project cannot be asked for anything yet
        if app.router.get().is_none() {
            let again_in = Some(Duration::from_secs(2));
            return Outcome { again_in, ..Outcome::failed("The project is still starting.") };
        }
        match go_on(app, &job.target).await {
            Ok(()) => Outcome::done(None),
            Err(error) => {
                let text = error.message.clone();
                let failed = sql!(
                    "UPDATE studio.imports SET state = 'failed', error = {text}, \
                        finished_at = now() WHERE id = {job.target} AND state <> 'cancelled'"
                );
                if let Err(error) = app.db.run(failed).await {
                    tracing::error!(?error, "a failed import could not be written down");
                }
                Outcome { give_up: true, ..Outcome::failed(error.message) }
            }
        }
    }
}

async fn go_on(app: &Arc<App>, id: &str) -> Result<()> {
    let db = &app.db;
    let begun = sql!(
        "UPDATE studio.imports SET state = 'running' WHERE id = {id} \
            AND state IN ('queued', 'running') \
            RETURNING sealed, plan, parts, step, place, progress, results"
    );
    let Some(row) = db.maybe::<Record>(begun).await? else { return Ok(()) };
    let Some(sealed) = row.get::<_, Option<Vec<u8>>>(0) else { return Ok(()) };
    let keys: Keys =
        serde_json::from_slice(&app.seal.open(&purpose(id), &sealed)?).map_err(Error::internal)?;
    let plan: Plan = serde_json::from_value(row.get(1)).map_err(Error::internal)?;
    let steps = steps(&plan, &row.get::<_, Vec<String>>(2), keys.has_files());
    let mut at = row.get::<_, i32>(3) as usize;
    let ctx = Ctx {
        credential: Credential::Secret { id: format!("import:{id}") },
        values: app.keys().values.clone(),
        ..Default::default()
    };
    let mut work = Move {
        id: id.into(),
        source: keys.connect(app.settings.functions.private_network).await?,
        plan,
        keys,
        studio: Studio { app: app.clone(), ctx },
        place: row.get::<_, Option<Value>>(4).unwrap_or_default(),
        progress: row.get::<_, Value>(5).as_object().cloned().unwrap_or_default(),
        results: row.get(6),
        until: Instant::now() + TURN,
    };
    while let Some(step) = steps.get(at) {
        let went = match step {
            Step::Tables => work.tables().await?,
            Step::People => work.people().await?,
            Step::Rows(table) => work.rows(*table).await?,
            Step::Finish => work.finish().await?,
            Step::Files(bucket) => work.files(*bucket).await?,
            Step::Settings => work.settings().await?,
        };
        if went == Went::Done {
            at += 1;
            work.place = Value::Null;
        }
        if !work.keep(at).await? {
            return Ok(()); // stopped
        }
        if Instant::now() > work.until && at < steps.len() {
            Jobs::enqueue(db, &job(id)).await?;
            app.jobs.wake();
            return Ok(());
        }
    }
    // it is all here: what opened the other project is no longer needed
    db.run(sql!(
        "UPDATE studio.imports SET state = 'done', sealed = NULL, finished_at = now() \
            WHERE id = {id} AND state = 'running'"
    ))
    .await?;
    Ok(())
}

impl Move {
    /// Writes down how far it is. False when someone stopped it.
    async fn keep(&self, step: usize) -> Result<bool> {
        let progress = Value::Object(self.progress.clone());
        let kept = self
            .studio
            .db()
            .run(sql!(
                "UPDATE studio.imports SET step = {step as i32}, place = {self.place}, \
                    progress = {progress}, results = {self.results} \
                    WHERE id = {self.id} AND state = 'running'"
            ))
            .await?;
        Ok(kept > 0)
    }

    fn progress(&mut self, step: &str, more: i64, total: i64) {
        let done = self.progress.get(step).map_or(0, |known| known["done"].as_i64().unwrap_or(0));
        // the total is what the other database guessed
        let (done, total) = (done + more, total.max(done + more));
        self.progress.insert(step.into(), json!({"done": done, "total": total}));
    }

    /// Something to say about a result: the first few are kept.
    fn warn(&mut self, part: &str, text: String) {
        let list = &mut self.results[part]["warnings"];
        if !list.is_array() {
            *list = json!([]);
        }
        if let Some(list) = list.as_array_mut()
            && list.len() < 20
            && !list.contains(&json!(text))
        {
            list.push(json!(text));
        }
    }
}
