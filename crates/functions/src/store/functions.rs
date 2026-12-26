//! The rows of functions and their versions.

use deadpool_postgres::GenericClient;
use kernel::{App, Ctx, Result};
use serde_json::{Value, json};

use crate::deploy::Built;
use crate::state::missing;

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
             jsonb_build_object('source', v.source) FROM fn.functions f JOIN fn.versions v ON \
             v.function = f.name AND v.version = f.version WHERE f.name = $1"
    );
    Ok(app
        .db()
        .await?
        .query_opt(&sql, &[&name])
        .await?
        .ok_or_else(|| missing(name))?
        .get(0))
}

/// Writes a version down and lets go of the oldest.
pub async fn save_version(
    client: &impl GenericClient,
    ctx: &Ctx,
    name: &str,
    version: i32,
    source: &str,
    built: &Built,
    note: &str,
) -> Result<()> {
    client
        .execute(
            "INSERT INTO fn.versions (function, version, source, code, \
             packages, lock, note, created_by) VALUES ($1, $2, $3, $4, $5, $6, $7, $8)",
            &[
                &name,
                &version,
                &source,
                &built.code,
                &json!(built.packages),
                &json!(built.lock),
                &note,
                &ctx.actor(),
            ],
        )
        .await?;
    client
        .execute(
            "DELETE FROM fn.versions WHERE function = $1 AND version <= $2",
            &[&name, &(version - KEPT)],
        )
        .await?;
    Ok(())
}
