//! `/webhooks/v1/manage/outgoing`: the addresses that are told what happens here.

use crate::engine::Json;
use ax1s_db::{Sql, sql};
use ax1s_http::{Query, Status, delete, get, patch, post};
use std::collections::BTreeMap;
use std::sync::Arc;

use crate::engine::app::audit;
use crate::engine::jobs::{Jobs, NewJob};
use crate::engine::{Admin, App, Error, Result};
use chrono::{DateTime, Utc};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::functions::names;
use crate::functions::state::{LISTENING, of};
use crate::functions::store::endpoints::{ENDPOINT, find_endpoint};
use crate::functions::store::page::{Filters, Page};
use crate::functions::webhooks::sending::{DELIVERY_JOB, check_endpoint, message, sealed_headers};
use crate::functions::webhooks::signing::new_secret;

/// What the test message is called.
const TEST: &str = "webhook.test";

/// What an address is made from.
#[derive(Deserialize)]
pub struct New {
    pub name: Option<String>,
    pub headers: Option<BTreeMap<String, String>>,
    pub url: String,
    pub events: Vec<String>,
    #[serde(default)]
    pub description: String,
    #[serde(default = "yes")]
    pub enabled: bool,
}
fn yes() -> bool {
    true
}
/// What can be changed. What is left out stays as it is.
#[derive(Deserialize)]
pub struct Change {
    pub headers: Option<BTreeMap<String, String>>,
    pub url: Option<String>,
    pub events: Option<Vec<String>>,
    pub description: Option<String>,
    pub enabled: Option<bool>,
}
/// What a list can be narrowed to.
#[derive(Deserialize)]
pub struct Asked {
    pub q: Option<String>,
}
/// `GET …/outgoing`: a page of them.
#[get("/webhooks/v1/manage/outgoing")]
pub async fn list(
    app: Arc<App>,
    _: Admin,
    Query(page): Query<Page>,
    Query(asked): Query<Asked>,
) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("position(lower($) IN lower(e.url || ' ' || e.description)) > 0", asked.q);
    Ok(Json(
        page.of(
            &app.db,
            &format!("SELECT e.id, {ENDPOINT} AS row FROM fn.endpoints e WHERE {{}}"),
            "id DESC",
            &filters,
        )
        .await?,
    ))
}

/// `POST …/outgoing`: adds an address. Its secret is in this answer and never shown again.
#[post("/webhooks/v1/manage/outgoing")]
pub async fn create(
    app: Arc<App>,
    ctx: Admin,
    Json(new): Json<New>,
) -> Result<(Status, Json<Value>)> {
    check_endpoint(&app, Some(&new.url), Some(&new.events), Some(&new.description))?;
    let (id, secret) = (crate::engine::id(), new_secret());
    // one without a name goes by its id, which no one had to think up and so is not checked
    if let Some(name) = &new.name {
        names::name(name)?;
    }
    let name = new.name.clone().unwrap_or_else(|| id.to_lowercase());
    let (header_names, sealed) = sealed_headers(&app, new.headers.as_ref())?;
    let db = &app.db;
    let have = db.value(sql!("SELECT count(*) FROM fn.endpoints")).await?;
    app.allowance.one_more("max_webhooks", have, "webhooks")?;
    let made = db
        .run(Sql::numbered(
            "INSERT INTO fn.endpoints (id, url, events, description, \
             enabled, sealed, name, header_names, headers) VALUES ($1, $2, $3, $4, $5, $6, $7, \
             coalesce($8, '{}'::text[]), $9) ON CONFLICT (name) DO NOTHING",
            &[
                &id,
                &new.url,
                &new.events,
                &new.description,
                &new.enabled,
                &app.seal.seal("webhook", secret.as_bytes()),
                &name,
                &header_names,
                &sealed,
            ],
        ))
        .await?;
    if made == 0 {
        return Err(Error::conflict(format!("The name {name} is taken.")).code("already_exists"));
    }
    audit(db, &ctx, "webhook.created", &id, json!({"url": new.url, "events": new.events})).await?;
    of(&app)?.changed(&app, LISTENING).await?;
    let mut made = find_endpoint(&app, &id).await?;
    made["secret"] = secret.into();
    Ok((Status::CREATED, Json(made)))
}

/// `GET …/outgoing/{id}`: one, by its id or its name.
#[get("/webhooks/v1/manage/outgoing/{id}")]
pub async fn show(app: Arc<App>, _: Admin, id: String) -> Result<Json<Value>> {
    Ok(Json(find_endpoint(&app, &id).await?))
}
/// `PATCH …/outgoing/{id}`.
#[patch("/webhooks/v1/manage/outgoing/{id}")]
pub async fn change(
    app: Arc<App>,
    ctx: Admin,
    id: String,
    Json(new): Json<Change>,
) -> Result<Json<Value>> {
    check_endpoint(&app, new.url.as_deref(), new.events.as_deref(), new.description.as_deref())?;
    let (header_names, sealed) = sealed_headers(&app, new.headers.as_ref())?;
    let db = &app.db;
    // a new address, or turning it on, is another chance
    let again = new.enabled == Some(true) || new.url.is_some();
    db
        .run(sql!("UPDATE fn.endpoints SET url = coalesce({new.url}, url), events = \
             coalesce({new.events}, events), description = coalesce({new.description}, description), enabled = \
             coalesce({new.enabled}, enabled),
        failing_since = CASE WHEN {again} THEN NULL ELSE failing_since END, failures = CASE \
             WHEN {again} THEN 0 ELSE failures END, off_reason = CASE WHEN {again} THEN NULL ELSE \
             off_reason END, header_names = coalesce({header_names}, header_names), headers = coalesce({sealed}, \
             headers) WHERE id = {id}"))
        .await?;
    let now = find_endpoint(&app, &id).await?;
    audit(
        db,
        &ctx,
        "webhook.changed",
        &id,
        json!({"url": new.url, "events": new.events, "enabled": new.enabled}),
    )
    .await?;
    of(&app)?.changed(&app, LISTENING).await?;
    Ok(Json(now))
}

/// `DELETE …/outgoing/{id}`: also cancels what still waits to be sent to it.
#[delete("/webhooks/v1/manage/outgoing/{id}")]
pub async fn remove(app: Arc<App>, ctx: Admin, id: String) -> Result<Status> {
    find_endpoint(&app, &id).await?;
    let db = &app.db;
    let tx = db.begin().await?;
    tx.run(sql!("DELETE FROM fn.endpoints WHERE id = {id}")).await?;
    tx.run(sql!(
        "UPDATE pb.jobs SET state = 'cancelled', finished_at = now() \
             WHERE kind = {DELIVERY_JOB} AND target = {id} AND state = 'waiting'"
    ))
    .await?;
    audit(&tx, &ctx, "webhook.deleted", &id, json!({})).await?;
    tx.commit().await?;
    of(&app)?.changed(&app, LISTENING).await?;
    Ok(Status::NO_CONTENT)
}

/// `POST …/outgoing/{id}/rotate`: a new secret signs from now on. For a day the old one signs as
/// well, so the receiver can change over without missing a message.
#[post("/webhooks/v1/manage/outgoing/{id}/rotate")]
pub async fn rotate(app: Arc<App>, ctx: Admin, id: String) -> Result<Json<Value>> {
    find_endpoint(&app, &id).await?;
    let (db, secret) = (&app.db, new_secret());
    let until: DateTime<Utc> = db
        .value(Sql::numbered(
            "UPDATE fn.endpoints SET old_sealed = sealed, old_until = \
             now() + interval '1 day', sealed = $2 WHERE id = $1 RETURNING old_until",
            &[&id, &app.seal.seal("webhook", secret.as_bytes())],
        ))
        .await?;
    audit(db, &ctx, "webhook.rotated", &id, json!({})).await?;
    Ok(Json(json!({"secret": secret, "old_until": until})))
}

/// `POST …/outgoing/{id}/test`: sends a message that says hello, once.
#[post("/webhooks/v1/manage/outgoing/{id}/test")]
pub async fn test(app: Arc<App>, _: Admin, id: String) -> Result<(Status, Json<Value>)> {
    if find_endpoint(&app, &id).await?["enabled"] != true {
        return Err(Error::conflict("Turn the webhook on first.").code("turned_off"));
    }
    let job = NewJob {
        started_by: TEST.into(),
        max_attempts: 1,
        ..NewJob::new(
            DELIVERY_JOB,
            id,
            message(&crate::engine::id(), TEST, Utc::now(), &json!({"hello": "world"})),
        )
    };
    let made = Jobs::enqueue(&app.db, &job).await?;
    app.jobs.wake();
    Ok((Status::ACCEPTED, Json(json!({"id": made}))))
}
