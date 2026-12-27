//! `/webhooks/v1/manage/received`: the messages that came, and running one again.

use crate::engine::Json;
use ax1s_db::{Record, Sql, sql};
use ax1s_http::{Query, Status, get, post};
use std::sync::Arc;

use crate::engine::app::audit;
use crate::engine::{Admin, App, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::functions::store::page::{Filters, Page};
use crate::functions::webhooks::receiving::start_function;
use crate::functions::webhooks::verify::contents;

/// A message's state: its run's, or that it was refused.
const STATE: &str = "CASE WHEN r.refused IS NOT NULL THEN 'refused' ELSE \
             coalesce(j.state, 'received') END";
/// A message as Studio shows it.
fn received_row() -> String {
    format!(
        "jsonb_build_object('id', r.id, 'source', r.source, 'event', \
             nullif(r.type, ''), 'state', {STATE}, 'error', coalesce(r.refused, j.error), \
             'ip', nullif(r.ip, ''), 'at', r.at, 'size', length(r.body), 'repeats', r.repeats, \
             'run', r.job)"
    )
}

/// What a list can be narrowed to.
#[derive(Deserialize)]
pub struct Which {
    pub source: Option<String>,
    pub state: Option<String>,
}
/// `GET …/received`: a page of them, newest first.
#[get("/webhooks/v1/manage/received")]
pub async fn list(
    app: Arc<App>,
    _: Admin,
    Query(page): Query<Page>,
    Query(which): Query<Which>,
) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("r.source = $", which.source);
    filters.add(&format!("{STATE} = $"), which.state);
    Ok(Json(
        page.of(
            &app.db,
            &format!(
                "SELECT r.id, {} AS row FROM fn.received r LEFT JOIN pb.jobs \
             j ON j.id = r.job WHERE {{}}",
                received_row()
            ),
            "id DESC",
            &filters,
        )
        .await?,
    ))
}

/// `GET …/received/{id}`: one, with its headers and what it said.
#[get("/webhooks/v1/manage/received/{id}")]
pub async fn one(app: Arc<App>, _: Admin, id: String) -> Result<Json<Value>> {
    let sql = format!(
        "SELECT {}, r.headers, r.body FROM fn.received r LEFT JOIN \
             pb.jobs j ON j.id = r.job WHERE r.id = $1",
        received_row()
    );
    let row =
        app.db.maybe::<Record>(Sql::numbered(sql, &[&id])).await?.ok_or_else(|| {
            Error::not_found("There is no such message. Only the latest are kept.")
        })?;
    let (mut out, headers, body): (Value, Value, Vec<u8>) = (row.get(0), row.get(1), row.get(2));
    out["body"] = if body.is_empty() {
        Value::Null
    } else {
        contents(&body, headers["content-type"].as_str().unwrap_or_default())
    };
    out["raw"] = String::from_utf8_lossy(&body).into();
    out["headers"] = headers;
    Ok(Json(out))
}

/// Runs the function its address has now with the message, once more.
#[post("/webhooks/v1/manage/received/{id}/replay")]
pub async fn replay(app: Arc<App>, ctx: Admin, id: String) -> Result<(Status, Json<Value>)> {
    let db = &app.db;
    let tx = db.begin().await?;
    let row = tx
        .maybe::<Record>(sql!(
            "SELECT s.name, s.function, r.refused IS NOT NULL, \
             coalesce(j.state IN ('waiting', 'running'), false) FROM fn.received r JOIN \
             fn.sources s ON s.name = r.source LEFT JOIN pb.jobs j ON j.id = r.job WHERE r.id \
             = {id} FOR UPDATE OF r"
        ))
        .await?
        .filter(|row| !row.get::<_, bool>(2))
        .ok_or_else(|| Error::not_found("There is no such message, or it was refused."))?;
    if row.get(3) {
        return Err(Error::conflict("It is still waiting or running.").code("not_finished"));
    }
    let function = row.get::<_, Option<String>>(1).ok_or_else(|| {
        Error::conflict("Choose a function for this webhook first.").code("no_function")
    })?;
    let job = start_function(&tx, &id, &row.get::<_, String>(0), &function).await?;
    audit(&tx, &ctx, "received.replayed", &id, json!({"as": job})).await?;
    tx.commit().await?;
    app.jobs.wake();
    Ok((Status::ACCEPTED, Json(json!({"id": job}))))
}
