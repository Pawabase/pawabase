//! The rows of functions and their versions.

use crate::engine::{App, Ctx, Result};
use ax1s_db::{Executor, Record, Sql, sql};
use serde_json::{Value, json};

use crate::functions::deploy::Built;
use crate::functions::deploy::Files;
use crate::functions::state::missing;

/// Versions kept of each function, to go back to.
const KEPT: i32 = 30;

/// A function as Studio shows it, without its source.
pub const FUNCTION: &str = "jsonb_build_object('name', f.name, 'description', \
             f.description, 'access', f.access, 'admin', f.admin, 'sql', f.sql, 'timeout', \
             f.timeout, 'version', f.version, 'packages', v.packages, 'size', length(v.code),
    'created_at', f.created_at, 'updated_at', f.updated_at)";
/// How often it ran and failed since midnight in UTC.
pub const TODAY: &str = "jsonb_build_object('runs_today', (SELECT count(*) FROM \
             fn.calls c WHERE c.function = f.name AND c.at >= date_trunc('day', now())) + \
             (SELECT count(*) FROM pb.jobs j WHERE j.kind = 'function' AND j.target = f.name \
             AND j.created_at >= date_trunc('day', now())),
    'failed_today', (SELECT count(*) FROM fn.calls c WHERE c.function = f.name AND \
             c.failed AND c.at >= date_trunc('day', now())) + (SELECT count(*) FROM pb.jobs j \
             WHERE j.kind = 'function' AND j.target = f.name AND j.state = 'failed' AND \
             j.created_at >= date_trunc('day', now())))";
/// One function with its source, as Studio shows it.
pub async fn find_function(app: &App, name: &str) -> Result<Value> {
    let sql = format!(
        "SELECT {FUNCTION} || {TODAY} || \
             jsonb_build_object('source', v.source, 'files', v.files) FROM fn.functions f JOIN fn.versions v ON \
             v.function = f.name AND v.version = f.version WHERE f.name = $1"
    );
    Ok(app
        .db
        .maybe::<Record>(Sql::numbered(sql, &[&name]))
        .await?
        .ok_or_else(|| missing(name))?
        .get(0))
}

/// Writes a version down and lets go of the oldest.
pub async fn save_version(
    db: &dyn Executor,
    ctx: &Ctx,
    name: &str,
    version: i32,
    source: &str,
    files: &Files,
    built: &Built,
    note: &str,
) -> Result<()> {
    db
        .run(sql!("INSERT INTO fn.versions (function, version, source, files, code, \
             packages, lock, note, created_by) VALUES ({name}, {version}, {source}, {json!(files)}, {built.code}, {json!(built.packages)}, {json!(built.lock)}, {note}, {ctx.actor()})"))
        .await?;
    db.run(sql!("DELETE FROM fn.versions WHERE function = {name} AND version <= {version - KEPT}"))
        .await?;
    Ok(())
}
