//! `/webhooks/v1/manage/outgoing`: the addresses that are told what happens here.

use std::collections::BTreeMap;
use std::sync::Arc;

use axum::Json;
use axum::extract::{Path, Query, State};
use axum::http::StatusCode;
use chrono::{DateTime, Utc};
use kernel::app::audit;
use kernel::jobs::{Jobs, NewJob};
use kernel::{Admin, App, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::names;
use crate::state::{LISTENING, of};
use crate::store::endpoints::{ENDPOINT, find_endpoint};
use crate::store::page::{Filters, Page};
use crate::webhooks::sending::{DELIVERY_JOB, check_endpoint, message, sealed_headers};
use crate::webhooks::signing::new_secret;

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
pub async fn list(
    State(app): State<Arc<App>>,
    _: Admin,
    Query(page): Query<Page>,
    Query(asked): Query<Asked>,
) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add(
        "position(lower($) IN lower(e.url || ' ' || e.description)) > 0",
        asked.q,
    );
    Ok(Json(
        page.of(
            &app.db().await?,
            &format!("SELECT e.id, {ENDPOINT} AS row FROM fn.endpoints e WHERE {{}}"),
            "id DESC",
            &filters,
        )
        .await?,
    ))
}

/// `POST …/outgoing`: adds an address. Its secret is in this answer and never shown again.
pub async fn create(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Json(new): Json<New>,
) -> Result<(StatusCode, Json<Value>)> {
    check_endpoint(
        &app,
        Some(&new.url),
        Some(&new.events),
        Some(&new.description),
    )?;
    let (id, secret) = (kernel::id(), new_secret());
    // one without a name goes by its id, which no one had to think up and so is not checked
    if let Some(name) = &new.name {
        names::name(name)?;
    }
    let name = new.name.clone().unwrap_or_else(|| id.to_lowercase());
    let (header_names, sealed) = sealed_headers(&app, new.headers.as_ref())?;
    let client = app.db().await?;
    let made = client
        .execute(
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
        )
        .await?;
    if made == 0 {
        return Err(Error::conflict(format!("The name {name} is taken.")).code("already_exists"));
    }
    audit(
        &client,
        &ctx,
        "webhook.created",
        &id,
        json!({"url": new.url, "events": new.events}),
    )
    .await?;
    of(&app)?.changed(&app, LISTENING).await?;
    let mut made = find_endpoint(&app, &id).await?;
    made["secret"] = secret.into();
    Ok((StatusCode::CREATED, Json(made)))
}

/// `GET …/outgoing/{id}`: one, by its id or its name.
pub async fn get(
    State(app): State<Arc<App>>,
    _: Admin,
    Path(id): Path<String>,
) -> Result<Json<Value>> {
    Ok(Json(find_endpoint(&app, &id).await?))
}
/// `PATCH …/outgoing/{id}`.
pub async fn change(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(id): Path<String>,
    Json(new): Json<Change>,
) -> Result<Json<Value>> {
    check_endpoint(
        &app,
        new.url.as_deref(),
        new.events.as_deref(),
        new.description.as_deref(),
    )?;
    let (header_names, sealed) = sealed_headers(&app, new.headers.as_ref())?;
    let client = app.db().await?;
    // a new address, or turning it on, is another chance
    let again = new.enabled == Some(true) || new.url.is_some();
    client
        .execute(
            "UPDATE fn.endpoints SET url = coalesce($2, url), events = \
             coalesce($3, events), description = coalesce($4, description), enabled = \
             coalesce($5, enabled),
        failing_since = CASE WHEN $6 THEN NULL ELSE failing_since END, failures = CASE \
             WHEN $6 THEN 0 ELSE failures END, off_reason = CASE WHEN $6 THEN NULL ELSE \
             off_reason END, header_names = coalesce($7, header_names), headers = coalesce($8, \
             headers) WHERE id = $1",
            &[
                &id,
                &new.url,
                &new.events,
                &new.description,
                &new.enabled,
                &again,
                &header_names,
                &sealed,
            ],
        )
        .await?;
    let now = find_endpoint(&app, &id).await?;
    audit(
        &client,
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
pub async fn remove(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(id): Path<String>,
) -> Result<StatusCode> {
    find_endpoint(&app, &id).await?;
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    tx.execute("DELETE FROM fn.endpoints WHERE id = $1", &[&id])
        .await?;
    tx.execute(
        "UPDATE pb.jobs SET state = 'cancelled', finished_at = now() \
             WHERE kind = $1 AND target = $2 AND state = 'waiting'",
        &[&DELIVERY_JOB, &id],
    )
    .await?;
    audit(&tx, &ctx, "webhook.deleted", &id, json!({})).await?;
    tx.commit().await?;
    of(&app)?.changed(&app, LISTENING).await?;
    Ok(StatusCode::NO_CONTENT)
}

/// `POST …/outgoing/{id}/rotate`: a new secret signs from now on. For a day the old one signs as
/// well, so the receiver can change over without missing a message.
pub async fn rotate(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(id): Path<String>,
) -> Result<Json<Value>> {
    find_endpoint(&app, &id).await?;
    let (client, secret) = (app.db().await?, new_secret());
    let until: DateTime<Utc> = client
        .query_one(
            "UPDATE fn.endpoints SET old_sealed = sealed, old_until = \
             now() + interval '1 day', sealed = $2 WHERE id = $1 RETURNING old_until",
            &[&id, &app.seal.seal("webhook", secret.as_bytes())],
        )
        .await?
        .get(0);
    audit(&client, &ctx, "webhook.rotated", &id, json!({})).await?;
    Ok(Json(json!({"secret": secret, "old_until": until})))
}

/// `POST …/outgoing/{id}/test`: sends a message that says hello, once.
pub async fn test(
    State(app): State<Arc<App>>,
    _: Admin,
    Path(id): Path<String>,
) -> Result<(StatusCode, Json<Value>)> {
    if find_endpoint(&app, &id).await?["enabled"] != true {
        return Err(Error::conflict("Turn the webhook on first.").code("turned_off"));
    }
    let job = NewJob {
        started_by: TEST.into(),
        max_attempts: 1,
        ..NewJob::new(
            DELIVERY_JOB,
            id,
            message(&kernel::id(), TEST, Utc::now(), &json!({"hello": "world"})),
        )
    };
    let made = Jobs::enqueue(&app.db().await?, &job).await?;
    app.jobs.wake();
    Ok((StatusCode::ACCEPTED, Json(json!({"id": made}))))
}
