//! The versions a function had, and going back to one.

use std::sync::Arc;

use axum::Json;
use axum::extract::{Path, Query, State};
use kernel::app::audit;
use kernel::{Admin, App, Error, Result};
use serde_json::{Value, json};

use crate::state::{FUNCTIONS, missing, of};
use crate::store::functions::find_function;
use crate::store::page::{Filters, Page};

/// `GET …/versions`: the kept ones, newest first.
pub async fn versions(
    State(app): State<Arc<App>>,
    _: Admin,
    Path(name): Path<String>,
    Query(page): Query<Page>,
) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("f.name = $", Some(name));
    let row = "jsonb_build_object('version', v.version, 'created_at', \
             v.created_at, 'created_by', v.created_by, 'size', length(v.code), 'packages', \
             v.packages, 'note', v.note, 'live', v.version = f.version)";
    Ok(Json(
        page.of(
            &app.db().await?,
            &format!(
                "SELECT v.version, {row} AS row FROM fn.versions v JOIN \
             fn.functions f ON f.name = v.function WHERE {{}}"
            ),
            "version DESC",
            &filters,
        )
        .await?,
    ))
}

/// `GET …/versions/{version}`: one, with its source.
pub async fn version(
    State(app): State<Arc<App>>,
    _: Admin,
    Path((name, version)): Path<(String, i32)>,
) -> Result<Json<Value>> {
    let sql = "SELECT jsonb_build_object('version', version, 'source', \
             source, 'packages', packages, 'note', note, 'created_at', created_at, \
             'created_by', created_by) FROM fn.versions WHERE function = $1 AND version = $2";
    Ok(Json(
        app.db()
            .await?
            .query_opt(sql, &[&name, &version])
            .await?
            .ok_or_else(|| gone(&name, version))?
            .get(0),
    ))
}

/// `POST …/versions/{version}/restore`: deploys an earlier version again, as the next one. It is
/// not built again, so it is the very same code.
pub async fn restore(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path((name, version)): Path<(String, i32)>,
) -> Result<Json<Value>> {
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let now: i32 = tx
        .query_opt(
            "SELECT version FROM fn.functions WHERE name = $1 FOR UPDATE",
            &[&name],
        )
        .await?
        .ok_or_else(|| missing(&name))?
        .get(0);
    let made = tx
        .execute(
            "INSERT INTO fn.versions (function, version, source, code, \
             packages, lock, note, created_by) SELECT function, $3, source, code, packages, \
             lock, $4, $5 FROM fn.versions WHERE function = $1 AND version = $2",
            &[
                &name,
                &version,
                &(now + 1),
                &format!("Back to version {version}"),
                &ctx.actor(),
            ],
        )
        .await?;
    if made == 0 {
        return Err(gone(&name, version));
    }
    tx.execute(
        "UPDATE fn.functions SET version = $2, updated_at = now() WHERE name = $1",
        &[&name, &(now + 1)],
    )
    .await?;
    audit(
        &tx,
        &ctx,
        "function.restored",
        &name,
        json!({"version": version}),
    )
    .await?;
    tx.commit().await?;
    of(&app)?.changed(&app, FUNCTIONS).await?;
    Ok(Json(find_function(&app, &name).await?))
}

/// The error for a version that was let go of, or never was.
fn gone(name: &str, version: i32) -> Error {
    Error::not_found(format!("Version {version} of {name} is not kept."))
}
