//! The versions a function had, and going back to one.

use crate::engine::Json;
use ax1s_db::{Record, Sql, sql};
use ax1s_http::{Query, get, post};
use std::sync::Arc;

use crate::engine::app::audit;
use crate::engine::{Admin, App, Error, Result};
use serde_json::{Value, json};

use crate::functions::state::{FUNCTIONS, missing, of};
use crate::functions::store::functions::find_function;
use crate::functions::store::page::{Filters, Page};

/// `GET …/versions`: the kept ones, newest first.
#[get("/functions/v1/manage/functions/{name}/versions")]
pub async fn versions(
    app: Arc<App>,
    _: Admin,
    name: String,
    Query(page): Query<Page>,
) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("f.name = $", Some(name));
    let row = "jsonb_build_object('version', v.version, 'created_at', \
             v.created_at, 'created_by', v.created_by, 'size', length(v.code), 'packages', \
             v.packages, 'note', v.note, 'live', v.version = f.version)";
    Ok(Json(
        page.of(
            &app.db,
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
#[get("/functions/v1/manage/functions/{name}/versions/{version}")]
pub async fn version(app: Arc<App>, _: Admin, name: String, version: i32) -> Result<Json<Value>> {
    let sql = "SELECT jsonb_build_object('version', version, 'source', \
             source, 'files', files, 'packages', packages, 'note', note, 'created_at', created_at, \
             'created_by', created_by) FROM fn.versions WHERE function = $1 AND version = $2";
    Ok(Json(
        app.db
            .maybe::<Record>(Sql::numbered(sql, &[&name, &version]))
            .await?
            .ok_or_else(|| gone(&name, version))?
            .get(0),
    ))
}

/// `POST …/versions/{version}/restore`: deploys an earlier version again, as the next one. It is
/// not built again, so it is the very same code.
#[post("/functions/v1/manage/functions/{name}/versions/{version}/restore")]
pub async fn restore(app: Arc<App>, ctx: Admin, name: String, version: i32) -> Result<Json<Value>> {
    let db = &app.db;
    let tx = db.begin().await?;
    let now: i32 = tx
        .maybe::<Record>(sql!("SELECT version FROM fn.functions WHERE name = {name} FOR UPDATE"))
        .await?
        .ok_or_else(|| missing(&name))?
        .get(0);
    let made = tx
        .run(Sql::numbered(
            "INSERT INTO fn.versions (function, version, source, files, code, \
             packages, lock, note, created_by) SELECT function, $3, source, files, code, packages, \
             lock, $4, $5 FROM fn.versions WHERE function = $1 AND version = $2",
            &[&name, &version, &(now + 1), &format!("Back to version {version}"), &ctx.actor()],
        ))
        .await?;
    if made == 0 {
        return Err(gone(&name, version));
    }
    tx.run(sql!(
        "UPDATE fn.functions SET version = {now + 1}, updated_at = now() WHERE name = {name}"
    ))
    .await?;
    audit(&tx, &ctx, "function.restored", &name, json!({"version": version})).await?;
    tx.commit().await?;
    of(&app)?.changed(&app, FUNCTIONS).await?;
    Ok(Json(find_function(&app, &name).await?))
}

/// The error for a version that was let go of, or never was.
fn gone(name: &str, version: i32) -> Error {
    Error::not_found(format!("Version {version} of {name} is not kept."))
}
