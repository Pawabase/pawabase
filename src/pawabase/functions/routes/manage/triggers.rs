//! What starts functions by itself: events and schedules.

use crate::engine::Json;
use ax1s_http::{Query, Status, delete, get, patch, post};
use std::sync::Arc;

use crate::engine::app::audit;
use crate::engine::jobs::{Jobs, NewJob};
use crate::engine::{Admin, App, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::functions::queue::RUN_JOB;
use crate::functions::state::{LISTENING, of};
use crate::functions::store::page::{Filters, Page};
use crate::functions::store::triggers::{TRIGGER, find_trigger, readable_page};
use crate::functions::triggers::every::Every;
use crate::functions::triggers::plan::Plan;

/// What a list of schedules can be narrowed to.
#[derive(Deserialize)]
pub struct Which {
    pub function: Option<String>,
    pub enabled: Option<bool>,
}
/// What a trigger is made from, or changed to.
#[derive(Deserialize)]
pub struct Asked {
    pub kind: Option<String>,
    pub event: Option<String>,
    pub cron: Option<String>,
    pub every: Option<Every>,
    pub timezone: Option<String>,
    pub data: Option<Value>,
    pub enabled: Option<bool>,
}
/// `GET …/functions/{name}/triggers`: a function's triggers.
#[get("/functions/v1/manage/functions/{name}/triggers")]
pub async fn list(
    app: Arc<App>,
    _: Admin,
    name: String,
    Query(asked): Query<Page>,
) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("t.function = $", Some(name));
    Ok(Json(readable_page(
        asked
            .of(
                &app.db().await?,
                &format!("SELECT t.id, {TRIGGER} AS row FROM fn.triggers t WHERE {{}}"),
                "id",
                &filters,
            )
            .await?,
    )))
}

/// `GET …/schedules`: every schedule of the project, the next to run first.
#[get("/functions/v1/manage/schedules")]
pub async fn schedules(
    app: Arc<App>,
    _: Admin,
    Query(asked): Query<Page>,
    Query(which): Query<Which>,
) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.also("t.kind = 'schedule'");
    filters.add("t.function = $", which.function);
    filters.add("t.enabled = $", which.enabled);
    Ok(Json(readable_page(
        asked
            .of(
                &app.db().await?,
                &format!(
                    "SELECT t.id, t.next_at, t.enabled, {TRIGGER} AS row FROM \
             fn.triggers t WHERE {{}}"
                ),
                "enabled DESC, next_at, id",
                &filters,
            )
            .await?,
    )))
}

/// `POST …/functions/{name}/triggers`: adds an event or a schedule.
#[post("/functions/v1/manage/functions/{name}/triggers")]
pub async fn create(
    app: Arc<App>,
    ctx: Admin,
    name: String,
    Json(asked): Json<Asked>,
) -> Result<(Status, Json<Value>)> {
    let functions = of(&app)?;
    functions.find(&app, &name).await?;
    let every = asked.every.as_ref().map(Every::seconds).transpose()?;
    let kind = asked
        .kind
        .unwrap_or_else(|| if asked.event.is_some() { "event" } else { "schedule" }.into());
    let plan = match kind.as_str() {
        "event" => Plan::event(asked.event)?,
        "schedule" => {
            Plan::schedule(asked.cron, every, asked.timezone.unwrap_or_else(|| "UTC".into()))?
        }
        _ => {
            return Err(
                Error::invalid("A trigger is an event or a schedule.").code("invalid_trigger")
            );
        }
    };
    let (id, client) = (crate::engine::id(), app.db().await?);
    client
        .execute(
            "INSERT INTO fn.triggers (id, function, kind, event, cron, \
             every, timezone, data, enabled, next_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, \
             $9, $10)",
            &[
                &id,
                &name,
                &kind,
                &plan.event,
                &plan.cron,
                &plan.every,
                &plan.timezone,
                &asked.data,
                &asked.enabled.unwrap_or(true),
                &plan.next_at,
            ],
        )
        .await?;
    audit(
        &client,
        &ctx,
        "trigger.created",
        &name,
        json!({"event": plan.event, "cron": plan.cron, "every": plan.every}),
    )
    .await?;
    functions.changed(&app, LISTENING).await?;
    Ok((Status::CREATED, Json(find_trigger(&app, &name, &id).await?)))
}

/// `PATCH …/triggers/{id}`: changes one. A schedule's next time is worked out anew.
#[patch("/functions/v1/manage/functions/{name}/triggers/{id}")]
pub async fn change(
    app: Arc<App>,
    ctx: Admin,
    name: String,
    id: String,
    Json(asked): Json<Asked>,
) -> Result<Json<Value>> {
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let row = tx
        .query_opt(
            "SELECT kind, event, cron, every, timezone FROM fn.triggers \
             WHERE id = $1 AND function = $2 FOR UPDATE",
            &[&id, &name],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such trigger."))?;
    let every = asked.every.as_ref().map(Every::seconds).transpose()?;
    let plan = if row.get::<_, &str>(0) == "event" {
        Plan::event(asked.event.or(row.get(1)))?
    } else {
        let (cron, every) = match (asked.cron, every) {
            (None, None) => (row.get(2), row.get(3)),
            given => given,
        };
        Plan::schedule(cron, every, asked.timezone.unwrap_or_else(|| row.get(4)))?
    };
    tx.execute(
        "UPDATE fn.triggers SET event = $2, cron = $3, every = $4, \
             timezone = $5, data = coalesce($6, data), enabled = coalesce($7, enabled), \
             next_at = $8 WHERE id = $1",
        &[
            &id,
            &plan.event,
            &plan.cron,
            &plan.every,
            &plan.timezone,
            &asked.data,
            &asked.enabled,
            &plan.next_at,
        ],
    )
    .await?;
    audit(
        &tx,
        &ctx,
        "trigger.changed",
        &name,
        json!({
            "event": plan.event,
            "cron": plan.cron,
            "every": plan.every,
            "enabled": asked.enabled
        }),
    )
    .await?;
    tx.commit().await?;
    of(&app)?.changed(&app, LISTENING).await?;
    Ok(Json(find_trigger(&app, &name, &id).await?))
}

/// `DELETE …/triggers/{id}`.
#[delete("/functions/v1/manage/functions/{name}/triggers/{id}")]
pub async fn remove(app: Arc<App>, ctx: Admin, name: String, id: String) -> Result<Status> {
    let client = app.db().await?;
    if client
        .execute("DELETE FROM fn.triggers WHERE id = $1 AND function = $2", &[&id, &name])
        .await?
        == 0
    {
        return Err(Error::not_found("There is no such trigger."));
    }
    audit(&client, &ctx, "trigger.deleted", &name, json!({"id": id})).await?;
    of(&app)?.changed(&app, LISTENING).await?;
    Ok(Status::NO_CONTENT)
}

/// `POST …/triggers/{id}/run`: runs a schedule now, beside its own times.
#[post("/functions/v1/manage/functions/{name}/triggers/{id}/run")]
pub async fn run(
    app: Arc<App>,
    ctx: Admin,
    name: String,
    id: String,
) -> Result<(Status, Json<Value>)> {
    let client = app.db().await?;
    let row = client
        .query_opt(
            "SELECT kind, data FROM fn.triggers WHERE id = $1 AND function = $2",
            &[&id, &name],
        )
        .await?
        .ok_or_else(|| Error::not_found("There is no such trigger."))?;
    if row.get::<_, &str>(0) != "schedule" {
        return Err(Error::conflict("Only a schedule can be run by hand. Send its event instead.")
            .code("not_a_schedule"));
    }
    let job = Jobs::enqueue(
        &client,
        &NewJob {
            started_by: "schedule".into(),
            ..NewJob::new(
                RUN_JOB,
                &name,
                json!({"data": row.get::<_, Option<Value>>(1), "schedule": id}),
            )
        },
    )
    .await?;
    audit(&client, &ctx, "trigger.run", &name, json!({"id": id})).await?;
    app.jobs.wake();
    Ok((Status::ACCEPTED, Json(json!({"id": job}))))
}
