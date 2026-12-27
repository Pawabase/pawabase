//! `/webhooks/v1/manage/deliveries`: every message that was sent, and how it went.

use crate::engine::Json;
use ax1s_http::{Query, Status, get, post};
use std::sync::Arc;

use crate::engine::app::audit;
use crate::engine::{Admin, App, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::functions::queue;
use crate::functions::store::page::{Filters, Page};
use crate::functions::webhooks::sending::DELIVERY_JOB;

/// A delivery as Studio shows it.
const DELIVERY: &str = "jsonb_build_object('id', j.id, 'endpoint', j.target, 'url', \
             e.url, 'event', j.payload->>'type', 'state', j.state, 'status', \
             j.result->'status', 'attempts', j.attempts, 'max_attempts', j.max_attempts,
    'error', j.error, 'ms', j.result->'ms', 'created_at', j.created_at, 'due_at', \
             j.due_at, 'finished_at', j.finished_at)";
/// What a list can be narrowed to.
#[derive(Deserialize)]
pub struct Which {
    pub endpoint: Option<String>,
    pub state: Option<String>,
}
/// `GET …/deliveries`: a page of them, newest first.
#[get("/webhooks/v1/manage/deliveries")]
pub async fn list(
    app: Arc<App>,
    _: Admin,
    Query(page): Query<Page>,
    Query(which): Query<Which>,
) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.also("j.kind = 'webhook'");
    filters.add("j.target = $", which.endpoint);
    filters.add("j.state = $", which.state);
    Ok(Json(
        page.of(
            &app.db().await?,
            &format!(
                "SELECT j.id, {DELIVERY} AS row FROM pb.jobs j LEFT JOIN \
             fn.endpoints e ON e.id = j.target WHERE {{}}"
            ),
            "id DESC",
            &filters,
        )
        .await?,
    ))
}

/// `GET …/deliveries/{id}`: one, with every try of it.
#[get("/webhooks/v1/manage/deliveries/{id}")]
pub async fn one(app: Arc<App>, _: Admin, id: String) -> Result<Json<Value>> {
    let sql = format!(
        "SELECT {DELIVERY} || jsonb_build_object('payload', \
             j.payload, 'response', j.result->'answer', 'tries', (SELECT \
             coalesce(jsonb_agg(jsonb_build_object('at', t.at, 'status', t.status, 'error', \
             t.error, 'answer', t.answer, 'ms', t.ms) ORDER BY t.id), '[]') FROM fn.tries t \
             WHERE t.job = j.id))
        FROM pb.jobs j LEFT JOIN fn.endpoints e ON e.id = j.target WHERE j.kind = \
             'webhook' AND j.id = $1"
    );
    Ok(Json(
        app.db()
            .await?
            .query_opt(&sql, &[&id])
            .await?
            .ok_or_else(|| Error::not_found("There is no such delivery."))?
            .get(0),
    ))
}

/// `POST …/deliveries/{id}/replay`: sends the same message again, with the same id.
#[post("/webhooks/v1/manage/deliveries/{id}/replay")]
pub async fn replay(app: Arc<App>, ctx: Admin, id: String) -> Result<(Status, Json<Value>)> {
    let client = app.db().await?;
    let made = queue::again(&client, DELIVERY_JOB, &id, false).await?;
    audit(&client, &ctx, "delivery.replayed", &id, json!({"as": made})).await?;
    app.jobs.wake();
    Ok((Status::ACCEPTED, Json(json!({"id": made}))))
}
