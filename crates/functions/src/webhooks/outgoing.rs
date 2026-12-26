//! Sending one message to one address. Signed as Standard Webhooks says, so receivers can check it with a library they have.

use std::{collections::BTreeMap, sync::Arc, time::Duration};
use axum::{Json, extract::{Path, Query, State}, http::StatusCode};
use chrono::{DateTime, TimeDelta, Utc};
use kernel::{Admin, App, Error, Result, app::audit, jobs::{Handler, Job, Jobs, NewJob, Outcome}, net};
use serde::Deserialize;
use serde_json::{Value, json};
use tokio_postgres::Row;
use crate::{names, page::{Filters, Page}, queue, state::{LISTENING, of}};
use super::signing::{new_secret, signed};

pub const KIND: &str = "webhook";
/// Eight tries, over about a day.
pub const TRIES: i32 = 8;
const WAITS: [u64; 7] = [30, 120, 600, 1800, 7200, 21600, 43200];
const TIME: Duration = Duration::from_secs(15);
/// The longest a receiver may ask to be left alone, in seconds.
const LONGEST: i64 = 24 * 3600;
const KEPT: usize = 4000;
/// An address nobody answered at for this long, over at least so many tries, is turned off.
const DEAD: TimeDelta = TimeDelta::days(3);
const DEAD_TRIES: i32 = 10;
const TEST: &str = "webhook.test";

pub fn message(id: &str, kind: &str, at: DateTime<Utc>, data: &Value) -> Value { json!({"id": id, "type": kind, "timestamp": at, "data": data}) }

/// What one try came to.
#[derive(Default)]
struct Tried { status: Option<i32>, error: Option<String>, answer: String, wait: Option<u64> }

pub struct Send(reqwest::Client);
impl Send {
    pub fn new(app: &App) -> Self { Self(net::public_client(app.settings.functions.private_network, TIME)) }

    async fn attempt(&self, app: &App, endpoint: &Row, id: &str, body: String) -> Tried {
        let fail = |error: String| Tried { error: Some(error), ..Default::default() };
        let to = match net::check(endpoint.get("url"), app.settings.functions.private_network) { Ok(to) => to, Err(error) => return fail(error.message) };
        let old: Option<Vec<u8>> = endpoint.get::<_, Option<DateTime<Utc>>>("old_until").filter(|until| *until > Utc::now()).and_then(|_| endpoint.get("old_sealed"));
        let mut secrets = Vec::new();
        for sealed in std::iter::once(endpoint.get::<_, Vec<u8>>("sealed")).chain(old) {
            match app.seal.open("webhook", &sealed) { Ok(secret) => secrets.push(String::from_utf8_lossy(&secret).into_owned()), Err(error) => { tracing::error!(%error, "a webhook's secret cannot be read"); return fail("Its secret could not be read. Make a new one.".into()); } }
        }
        let at = Utc::now().timestamp();
        let signature = secrets.iter().map(|secret| signed(secret, id, at, body.as_bytes())).collect::<Vec<_>>().join(" ");
        let own: std::collections::BTreeMap<String, String> = match endpoint.get::<_, Option<Vec<u8>>>("headers") { Some(sealed) => app.seal.open("webhook headers", &sealed).ok().and_then(|h| serde_json::from_slice(&h).ok()).unwrap_or_default(), None => Default::default() };
        let mut request = self.0.post(to);
        for (name, value) in own { request = request.header(name, value); }
        let sent = request.header("content-type", "application/json").header("user-agent", "Pawabase-Webhooks/1").header("webhook-id", id).header("webhook-timestamp", at).header("webhook-signature", signature).body(body).send().await;
        let mut reply = match sent {
            Ok(reply) => reply,
            Err(error) if error.is_timeout() => return fail(format!("It did not answer within {} seconds.", TIME.as_secs())),
            Err(error) if error.is_connect() => return fail("It could not be reached.".into()),
            Err(_) => return fail("The connection broke off.".into()),
        };
        let status = reply.status();
        let wait = reply.headers().get("retry-after").and_then(|v| v.to_str().ok()).and_then(|text| text.trim().parse::<i64>().ok().or_else(|| Some((DateTime::parse_from_rfc2822(text).ok()?.to_utc() - Utc::now()).num_seconds()))).filter(|s| *s > 0).map(|s| s.min(LONGEST) as u64);
        let mut raw = Vec::new();
        while raw.len() < KEPT { match reply.chunk().await { Ok(Some(part)) => raw.extend_from_slice(&part[..part.len().min(KEPT - raw.len())]), _ => break } }
        let answer = String::from_utf8_lossy(&raw).replace('\0', "");
        let error = match status.as_u16() { 200..=299 => None, 410 => Some("It answered 410: it wants no more messages.".into()), other => Some(format!("It answered {other}.")) };
        Tried { status: Some(status.as_u16().into()), error, answer, wait }
    }
}
#[async_trait::async_trait]
impl Handler for Send {
    async fn run(&self, app: &Arc<App>, job: &Job) -> Outcome {
        match deliver(self, app, job).await { Ok(outcome) => outcome, Err(error) => Outcome::failed(error.message) }
    }
}
async fn deliver(send: &Send, app: &Arc<App>, job: &Job) -> Result<Outcome> {
    let over = |error: &str| Ok(Outcome { give_up: true, ..Outcome::failed(error) });
    let endpoint = app.db().await?.query_opt("SELECT url, sealed, old_sealed, old_until, enabled, headers FROM fn.endpoints WHERE id = $1", &[&job.target]).await?;
    let Some(endpoint) = endpoint else { return over("The webhook was deleted.") };
    if !endpoint.get::<_, bool>("enabled") { return over("The webhook is turned off."); }
    // a message that is sent again keeps its id: receivers use it to notice one that comes twice
    let id = job.payload["id"].as_str().unwrap_or(&job.id);
    let started = std::time::Instant::now();
    let tried = send.attempt(app, &endpoint, id, job.payload.to_string()).await;
    let ms = started.elapsed().as_millis() as i32;
    let off = write(app, job, &tried, ms).await?;
    let planned = Duration::from_secs(WAITS[(job.attempt.max(1) as usize - 1).min(WAITS.len() - 1)]).mul_f64(rand::random_range(0.9..1.1));
    Ok(Outcome { ok: tried.error.is_none(), result: Some(json!({"status": tried.status, "answer": tried.answer, "ms": ms})), logs: None, error: tried.error, give_up: off, again_in: Some(tried.wait.map_or(planned, |s| planned.max(Duration::from_secs(s)))) })
}
/// Writes one try down. True when the webhook was turned off because of it.
async fn write(app: &App, job: &Job, tried: &Tried, ms: i32) -> Result<bool> {
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    tx.execute("INSERT INTO fn.tries (job, status, error, answer, ms) VALUES ($1, $2, $3, $4, $5)", &[&job.id, &tried.status, &tried.error, &tried.answer, &ms]).await?;
    let gone = tried.status == Some(410);
    let mut off = false;
    if tried.error.is_none() {
        tx.execute("UPDATE fn.endpoints SET failing_since = NULL, failures = 0 WHERE id = $1 AND failures > 0", &[&job.target]).await?;
    } else if let Some(row) = tx.query_opt("UPDATE fn.endpoints SET failing_since = coalesce(failing_since, now()), failures = failures + 1 WHERE id = $1 RETURNING failing_since, failures", &[&job.target]).await? {
        off = gone || (row.get::<_, i32>(1) >= DEAD_TRIES && Utc::now() - row.get::<_, DateTime<Utc>>(0) >= DEAD);
        let reason = if gone { "The address answered that it wants no more messages (410)." } else { "Nothing it was sent in three days arrived." };
        if off { tx.execute("UPDATE fn.endpoints SET enabled = false, off_reason = $2 WHERE id = $1", &[&job.target, &reason]).await?; }
    }
    tx.commit().await?;
    if off { of(app)?.changed(app, LISTENING).await?; }
    Ok(off)
}

// ── /webhooks/v1/manage/outgoing ──

const SHOWN: &str = "jsonb_build_object('id', e.id, 'name', e.name, 'headers', e.header_names, 'old_until', CASE WHEN e.old_until > now() THEN e.old_until END, 'url', e.url, 'events', e.events, 'description', e.description, 'enabled', e.enabled, 'created_at', e.created_at, 'failing_since', e.failing_since, 'off_reason', e.off_reason)";
#[derive(Deserialize)]
pub struct New { name: Option<String>, headers: Option<BTreeMap<String, String>>, url: String, events: Vec<String>, #[serde(default)] description: String, #[serde(default = "yes")] enabled: bool }
fn yes() -> bool { true }
#[derive(Deserialize)]
pub struct Change { headers: Option<BTreeMap<String, String>>, url: Option<String>, events: Option<Vec<String>>, description: Option<String>, enabled: Option<bool> }
/// What is sent with every message beside our own headers. Their values are sealed: only their names are shown.
fn headers(app: &App, given: Option<&BTreeMap<String, String>>) -> Result<(Option<Vec<String>>, Option<Vec<u8>>)> {
    let Some(given) = given else { return Ok((None, None)) };
    if given.len() > 20 { return Err(Error::invalid("At most 20 headers.")); }
    for (name, value) in given {
        let low = name.to_ascii_lowercase();
        if http::HeaderName::from_bytes(low.as_bytes()).is_err() || http::HeaderValue::from_str(value).is_err() || value.len() > 4000 { return Err(Error::invalid(format!("\"{name}\" cannot be sent as a header."))); }
        if crate::wire::is_hop(&low) || low.starts_with("webhook-") || matches!(low.as_str(), "host" | "content-type" | "content-length" | "user-agent") { return Err(Error::invalid(format!("The header {name} is ours."))); }
    }
    Ok((Some(given.keys().cloned().collect()), Some(app.seal.seal("webhook headers", json!(given).to_string().as_bytes()))))
}
fn check(app: &App, url: Option<&str>, events: Option<&[String]>, description: Option<&str>) -> Result<()> {
    if let Some(url) = url {
        if url.len() > 2000 { return Err(Error::invalid("The address is too long.").code("invalid_url")); }
        net::check(url, app.settings.functions.private_network)?;
    }
    if let Some(events) = events {
        if events.is_empty() || events.len() > 50 { return Err(Error::invalid("Say which events it is told about: 1 to 50.").code("invalid_event")); }
        for event in events { names::events(event)?; }
    }
    if description.is_some_and(|d| d.len() > 1000) { return Err(Error::invalid("The description is too long.")); }
    Ok(())
}
async fn one(app: &App, id: &str) -> Result<Value> {
    Ok(app.db().await?.query_opt(&format!("SELECT {SHOWN} FROM fn.endpoints e WHERE id = $1 OR name = $1"), &[&id]).await?.ok_or_else(|| Error::not_found("There is no such webhook."))?.get(0))
}
#[derive(Deserialize)] pub struct Asked { q: Option<String> }
pub async fn list(State(app): State<Arc<App>>, _: Admin, Query(page): Query<Page>, Query(asked): Query<Asked>) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("position(lower($) IN lower(e.url || ' ' || e.description)) > 0", asked.q);
    Ok(Json(page.of(&app.db().await?, &format!("SELECT e.id, {SHOWN} AS row FROM fn.endpoints e WHERE {{}}"), "id DESC", &filters).await?))
}
pub async fn create(State(app): State<Arc<App>>, ctx: Admin, Json(new): Json<New>) -> Result<(StatusCode, Json<Value>)> {
    check(&app, Some(&new.url), Some(&new.events), Some(&new.description))?;
    let (id, secret) = (kernel::id(), new_secret());
    let name = new.name.clone().unwrap_or_else(|| id.to_lowercase());
    names::name(&name)?;
    let (header_names, sealed) = headers(&app, new.headers.as_ref())?;
    let client = app.db().await?;
    let made = client.execute("INSERT INTO fn.endpoints (id, url, events, description, enabled, sealed, name, header_names, headers) VALUES ($1, $2, $3, $4, $5, $6, $7, coalesce($8, '{}'::text[]), $9) ON CONFLICT (name) DO NOTHING",
        &[&id, &new.url, &new.events, &new.description, &new.enabled, &app.seal.seal("webhook", secret.as_bytes()), &name, &header_names, &sealed]).await?;
    if made == 0 { return Err(Error::conflict(format!("The name {name} is taken.")).code("already_exists")); }
    audit(&client, &ctx, "webhook.created", &id, json!({"url": new.url, "events": new.events})).await?;
    of(&app)?.changed(&app, LISTENING).await?;
    let mut made = one(&app, &id).await?;
    made["secret"] = secret.into();
    Ok((StatusCode::CREATED, Json(made)))
}
pub async fn get(State(app): State<Arc<App>>, _: Admin, Path(id): Path<String>) -> Result<Json<Value>> { Ok(Json(one(&app, &id).await?)) }
pub async fn change(State(app): State<Arc<App>>, ctx: Admin, Path(id): Path<String>, Json(new): Json<Change>) -> Result<Json<Value>> {
    check(&app, new.url.as_deref(), new.events.as_deref(), new.description.as_deref())?;
    let (header_names, sealed) = headers(&app, new.headers.as_ref())?;
    let client = app.db().await?;
    // a new address, or turning it on, is another chance
    let again = new.enabled == Some(true) || new.url.is_some();
    client.execute("UPDATE fn.endpoints SET url = coalesce($2, url), events = coalesce($3, events), description = coalesce($4, description), enabled = coalesce($5, enabled),
        failing_since = CASE WHEN $6 THEN NULL ELSE failing_since END, failures = CASE WHEN $6 THEN 0 ELSE failures END, off_reason = CASE WHEN $6 THEN NULL ELSE off_reason END, header_names = coalesce($7, header_names), headers = coalesce($8, headers) WHERE id = $1",
        &[&id, &new.url, &new.events, &new.description, &new.enabled, &again, &header_names, &sealed]).await?;
    let now = one(&app, &id).await?;
    audit(&client, &ctx, "webhook.changed", &id, json!({"url": new.url, "events": new.events, "enabled": new.enabled})).await?;
    of(&app)?.changed(&app, LISTENING).await?;
    Ok(Json(now))
}
pub async fn remove(State(app): State<Arc<App>>, ctx: Admin, Path(id): Path<String>) -> Result<StatusCode> {
    one(&app, &id).await?;
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    tx.execute("DELETE FROM fn.endpoints WHERE id = $1", &[&id]).await?;
    tx.execute("UPDATE pb.jobs SET state = 'cancelled', finished_at = now() WHERE kind = $1 AND target = $2 AND state = 'waiting'", &[&KIND, &id]).await?;
    audit(&tx, &ctx, "webhook.deleted", &id, json!({})).await?;
    tx.commit().await?;
    of(&app)?.changed(&app, LISTENING).await?;
    Ok(StatusCode::NO_CONTENT)
}
/// A new secret signs from now on. For a day the old one signs as well, so the receiver can change over without missing a message.
pub async fn rotate(State(app): State<Arc<App>>, ctx: Admin, Path(id): Path<String>) -> Result<Json<Value>> {
    one(&app, &id).await?;
    let (client, secret) = (app.db().await?, new_secret());
    let until: DateTime<Utc> = client.query_one("UPDATE fn.endpoints SET old_sealed = sealed, old_until = now() + interval '1 day', sealed = $2 WHERE id = $1 RETURNING old_until", &[&id, &app.seal.seal("webhook", secret.as_bytes())]).await?.get(0);
    audit(&client, &ctx, "webhook.rotated", &id, json!({})).await?;
    Ok(Json(json!({"secret": secret, "old_until": until})))
}
pub async fn test(State(app): State<Arc<App>>, _: Admin, Path(id): Path<String>) -> Result<(StatusCode, Json<Value>)> {
    if one(&app, &id).await?["enabled"] != true { return Err(Error::conflict("Turn the webhook on first.").code("turned_off")); }
    let job = NewJob { started_by: TEST.into(), max_attempts: 1, ..NewJob::new(KIND, id, message(&kernel::id(), TEST, Utc::now(), &json!({"hello": "world"}))) };
    let made = Jobs::enqueue(&app.db().await?, &job).await?;
    app.jobs.wake();
    Ok((StatusCode::ACCEPTED, Json(json!({"id": made}))))
}

// ── /webhooks/v1/manage/deliveries ──

#[derive(Deserialize)] pub struct Which { endpoint: Option<String>, state: Option<String> }
const DELIVERY: &str = "jsonb_build_object('id', j.id, 'endpoint', j.target, 'url', e.url, 'event', j.payload->>'type', 'state', j.state, 'status', j.result->'status', 'attempts', j.attempts, 'max_attempts', j.max_attempts,
    'error', j.error, 'ms', j.result->'ms', 'created_at', j.created_at, 'due_at', j.due_at, 'finished_at', j.finished_at)";
pub async fn deliveries(State(app): State<Arc<App>>, _: Admin, Query(page): Query<Page>, Query(which): Query<Which>) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.also("j.kind = 'webhook'");
    filters.add("j.target = $", which.endpoint);
    filters.add("j.state = $", which.state);
    Ok(Json(page.of(&app.db().await?, &format!("SELECT j.id, {DELIVERY} AS row FROM pb.jobs j LEFT JOIN fn.endpoints e ON e.id = j.target WHERE {{}}"), "id DESC", &filters).await?))
}
pub async fn delivery(State(app): State<Arc<App>>, _: Admin, Path(id): Path<String>) -> Result<Json<Value>> {
    let sql = format!("SELECT {DELIVERY} || jsonb_build_object('payload', j.payload, 'response', j.result->'answer', 'tries', (SELECT coalesce(jsonb_agg(jsonb_build_object('at', t.at, 'status', t.status, 'error', t.error, 'answer', t.answer, 'ms', t.ms) ORDER BY t.id), '[]') FROM fn.tries t WHERE t.job = j.id))
        FROM pb.jobs j LEFT JOIN fn.endpoints e ON e.id = j.target WHERE j.kind = 'webhook' AND j.id = $1");
    Ok(Json(app.db().await?.query_opt(&sql, &[&id]).await?.ok_or_else(|| Error::not_found("There is no such delivery."))?.get(0)))
}
pub async fn replay(State(app): State<Arc<App>>, ctx: Admin, Path(id): Path<String>) -> Result<(StatusCode, Json<Value>)> {
    let client = app.db().await?;
    let made = queue::again(&client, KIND, &id, false).await?;
    audit(&client, &ctx, "delivery.replayed", &id, json!({"as": made})).await?;
    app.jobs.wake();
    Ok((StatusCode::ACCEPTED, Json(json!({"id": made}))))
}
