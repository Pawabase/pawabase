//! Moving a project here from Supabase: tables with their rows, rules, people, files and settings.
//!
//! Reading the other project makes a plan and changes nothing. Starting it does what the plan
//! says, as a job that goes on where it was when the server stops.
//!
//! - `source` connects to the other project, which is only read.
//! - `rules` says row level security as policies: the same, or stricter.
//! - `plan` is what will be made, tried out against this database before it is shown.
//! - `run` does it.
//! - here: the answers for the page.

mod plan;
mod rules;
mod run;
mod source;

use std::sync::Arc;

use ax1s_db::{Record, sql};
use serde_json::{Value, json};

use crate::engine::{App, Error, Result, jobs::Jobs};
use crate::studio::{
    answer::{Answer, done, later, nothing},
    client::Studio,
};
use plan::Plan;
use source::Keys;

const PARTS: [&str; 5] = ["definitions", "users", "data", "files", "settings"];
/// Keys of a move that nobody finished are let go of after this many days.
const KEEP_DAYS: i32 = 7;

/// Has the job queue bring moves here.
pub fn install(app: &Arc<App>) {
    app.jobs.handle(run::QUEUE, run::Mover);
}

fn purpose(id: &str) -> String {
    format!("import {id}")
}

/// `/studio/api/platform/imports…`.
pub async fn answer(studio: &Studio, method: &str, rest: &[&str], body: Value) -> Result<Answer> {
    Ok(match (method, rest) {
        ("GET", []) => list(studio).await?,
        ("POST", []) => create(studio, body).await?,
        ("GET", [id]) => show(studio, id).await?,
        ("DELETE", [id]) => {
            let gone = sql!(
                "DELETE FROM studio.imports WHERE id = {id} AND state NOT IN ('queued', 'running')"
            );
            if studio.db().run(gone).await? == 0 {
                return Err(Error::conflict("Stop it first."));
            }
            studio.audit("import.forgotten", id, json!({})).await?;
            return done();
        }
        ("POST", [id, "start"]) => start(studio, id, &body).await?,
        ("POST", [id, "cancel"]) => {
            let stop = sql!(
                "UPDATE studio.imports SET state = 'cancelled', finished_at = now() \
                    WHERE id = {id} AND state IN ('queued', 'running')"
            );
            studio.db().run(stop).await?;
            studio.audit("import.stopped", id, json!({})).await?;
            show(studio, id).await?
        }
        _ => return Err(nothing()),
    }
    .into())
}

const SHOWN: &str = "id, source, project, state, plan, parts, progress, results, made, error, \
    created_by, sealed IS NOT NULL, created_at, started_at, finished_at";

fn view(row: &Record, whole: bool) -> Result<Value> {
    type Moment = Option<chrono::DateTime<chrono::Utc>>;
    let plan: Plan = serde_json::from_value(row.get(4)).map_err(Error::internal)?;
    let state: String = row.get(3);
    let kept: bool = row.get(11);
    let mut shown = json!({
        "id": row.get::<_, String>(0),
        "source": row.get::<_, String>(1),
        "project": row.get::<_, String>(2),
        "state": state,
        "summary": plan.summary(),
        "parts": row.get::<_, Vec<String>>(5),
        "progress": row.get::<_, Value>(6),
        "results": row.get::<_, Value>(7),
        "deployed": row.get::<_, bool>(8),
        "error": row.get::<_, Option<String>>(9),
        "actor": row.get::<_, Option<String>>(10),
        "can_resume": kept && matches!(state.as_str(), "failed" | "cancelled"),
        "created_at": row.get::<_, Moment>(12),
        "started_at": row.get::<_, Moment>(13),
        "finished_at": row.get::<_, Moment>(14),
    });
    if whole {
        shown["findings"] = json!(plan.findings);
        shown["tables"] = json!(plan.tables);
        shown["buckets"] = json!(plan.buckets);
        shown["roles"] =
            plan.roles.iter().map(|role| (role.clone(), json!("a rule asks for it"))).collect();
        shown["files"] = plan.code();
        shown["plan"] = json!({"errors": plan.errors, "changes": []});
    }
    Ok(shown)
}

async fn list(studio: &Studio) -> Result<Value> {
    let db = studio.db();
    db.run(sql!(
        "UPDATE studio.imports SET sealed = NULL WHERE sealed IS NOT NULL \
            AND state NOT IN ('queued', 'running') \
            AND coalesce(finished_at, created_at) < now() - make_interval(days => {KEEP_DAYS})"
    ))
    .await?;
    let sql = format!("SELECT {SHOWN} FROM studio.imports ORDER BY created_at DESC LIMIT 100");
    let rows = db.all::<Record>(ax1s_db::Sql::raw(sql)).await?;
    let all: Vec<Value> = rows.iter().map(|row| view(row, false)).collect::<Result<_>>()?;
    Ok(json!({"imports": all}))
}

async fn show(studio: &Studio, id: &str) -> Result<Value> {
    let sql = format!("SELECT {SHOWN} FROM studio.imports WHERE id = $1");
    let row = studio.db().maybe::<Record>(ax1s_db::Sql::numbered(sql, &[&id])).await?;
    view(&row.ok_or_else(|| Error::not_found("There is no such import."))?, true)
}

/// Reads the other project and plans the move.
async fn create(studio: &Studio, body: Value) -> Result<Value> {
    if body["source"] != "supabase" {
        return Err(later("Importing from anything but Supabase"));
    }
    let app = &studio.app;
    let keys = Keys::read(&body["credentials"])?;
    let source = keys.connect(app.settings.functions.private_network).await?;
    let mut plan = Plan::make(&source, &keys).await?;
    let project = keys.project();
    let again: bool = app
        .db
        .value(sql!(
            "SELECT EXISTS (SELECT 1 FROM studio.imports WHERE project = {project} AND made)"
        ))
        .await?;
    // a second move of a project finds its own tables here
    plan.errors = if again { vec![] } else { run::try_out(app, &plan).await? };
    let id = crate::engine::id();
    let sealed = app.seal.seal(&purpose(&id), &serde_json::to_vec(&keys).map_err(Error::internal)?);
    let kept = serde_json::to_value(&plan).map_err(Error::internal)?;
    let by = studio.ctx.actor();
    app.db
        .run(sql!(
            "INSERT INTO studio.imports (id, source, project, sealed, plan, made, created_by) \
                VALUES ({id}, 'supabase', {project}, {sealed}, {kept}, {again}, {by})"
        ))
        .await?;
    studio.audit("import.planned", &id, json!({"project": project})).await?;
    show(studio, &id).await
}

async fn start(studio: &Studio, id: &str, body: &Value) -> Result<Value> {
    let asked: Vec<String> = match body["parts"].as_array() {
        Some(parts) => parts.iter().filter_map(|part| part.as_str().map(Into::into)).collect(),
        None => PARTS.map(Into::into).into(),
    };
    if asked.is_empty() || asked.iter().any(|part| !PARTS.contains(&part.as_str())) {
        return Err(Error::invalid(format!("Choose what to move: {}.", PARTS.join(", "))));
    }
    let now = show(studio, id).await?;
    if now["plan"]["errors"].as_array().is_some_and(|errors| !errors.is_empty()) {
        return Err(Error::invalid("Something is in the way, so nothing was changed."));
    }
    if now["deployed"] == false && !asked.iter().any(|part| part == "definitions") {
        return Err(Error::invalid("The tables have to come first."));
    }
    let tx = studio.db().begin().await?;
    let begun = tx
        .run(sql!(
            "UPDATE studio.imports SET state = 'queued', parts = {asked}, step = 0, place = NULL, \
                progress = '{{}}', results = '{{}}', error = NULL, started_at = now(), \
                finished_at = NULL WHERE id = {id} AND sealed IS NOT NULL \
                AND state NOT IN ('queued', 'running')"
        ))
        .await?;
    if begun == 0 {
        return Err(Error::conflict(
            "It is running already, or its keys were erased. Start a new import to copy again.",
        ));
    }
    Jobs::enqueue(&tx, &run::job(id)).await?;
    tx.commit().await?;
    studio.app.jobs.wake();
    studio.audit("import.started", id, json!({"parts": asked})).await?;
    show(studio, id).await
}
