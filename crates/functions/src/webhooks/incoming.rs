//! `POST /webhooks/v1/{name}`: a message from another service. Checked, written down, then answered: what the function does with it is never the sender's
//! to wait for.

use std::{sync::Arc, time::{Duration, Instant}};
use axum::{Json, body::to_bytes, extract::{Path, Query, Request, State}, http::{HeaderMap, StatusCode, header::RETRY_AFTER}, response::{IntoResponse, Response}};
use chrono::{DateTime, Utc};
use kernel::{Admin, App, Error, Open, Result, app::audit, jobs::{Jobs, NewJob}};
use serde::{Deserialize, Deserializer};
use serde_json::{Value, json};
use crate::{history::clean, names, page::{Filters, Page}, queue, run::Given, state::{Functions, lock, of}, wire};
use super::verify::{Kind, Options, check, contents};

const LARGEST: usize = 1 << 20;
/// Messages kept for each address, and refused ones.
const KEPT: i64 = 5000;
const KEPT_REFUSED: i64 = 200;

/// The sender's headers that are written down: not what opens something.
fn kept(headers: &HeaderMap) -> Value {
    let hidden = |name: &str| wire::is_hop(name) || matches!(name, "host" | "cookie" | "apikey" | "authorization" | "forwarded" | "x-real-ip") || name.starts_with("x-forwarded-");
    Value::Object(headers.iter().filter(|(name, _)| !hidden(name.as_str())).filter_map(|(name, value)| Some((name.to_string(), value.to_str().ok()?.into()))).collect())
}
/// Most senders keep a message that was not taken and send it again, so nothing is lost.
fn later(message: &str, seconds: u64) -> Response {
    let mut response = Error::unavailable(message).into_response();
    response.headers_mut().insert(RETRY_AFTER, seconds.into());
    response
}

pub async fn receive(State(app): State<Arc<App>>, Open(ctx): Open, Path(name): Path<String>, request: Request) -> Result<Response> {
    let functions = of(&app)?;
    let (parts, body) = request.into_parts();
    let row = {
        let client = app.db().await?;
        client.query_opt(&client.prepare_cached("SELECT kind, sealed, function, enabled, options FROM fn.sources WHERE name = $1").await?, &[&name]).await?.ok_or_else(|| Error::not_found("Nothing is received at this address."))?
    };
    let (kind, function): (Kind, Option<String>) = (kind_of(row.get(0))?, row.get(2));
    if !row.get::<_, bool>(3) { return Ok(later("This webhook is turned off for now.", 3600)); }
    let options: Options = serde_json::from_value(row.get(4)).unwrap_or_default();
    let secret = match row.get::<_, Option<Vec<u8>>>(1) { Some(sealed) => String::from_utf8(app.seal.open("incoming webhook", &sealed)?).unwrap_or_default(), None => String::new() };
    let body = to_bytes(body, LARGEST).await.map_err(|_| Error::new(StatusCode::PAYLOAD_TOO_LARGE, "too_large", "A webhook takes at most 1 MB."))?;
    let message = match check(kind, &options, &secret, &parts.headers, &body, Utc::now().timestamp()) {
        Ok(message) => message,
        Err(why) => {
            refuse(&app, &functions, &name, &why, &ctx.ip).await?;
            return Err(Error::unauthorized("The signature of this message was not accepted.").code("refused"));
        }
    };
    if let Some(answer) = message.answer { return Ok(Json(answer).into_response()); }
    if function.is_some() && functions.room(&app).await.is_err() { return Ok(later("Too much is waiting. Send it again later.", 60)); }
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let (id, kind): (String, String) = (kernel::id(), message.kind.replace('\0', "").chars().take(200).collect());
    let key = message.id.map(|key| if key.len() > 200 { kernel::crypto::sha256(&key) } else { key.replace('\0', "") });
    let made = tx.execute("INSERT INTO fn.received (id, source, key, type, ip, headers, body) VALUES ($1, $2, $3, $4, $5, $6, $7) ON CONFLICT (source, key) WHERE key IS NOT NULL DO NOTHING",
        &[&id, &name, &key, &kind, &ctx.ip, &clean(kept(&parts.headers)), &&body[..]]).await?;
    if made == 0 {
        // it was here before: the sender hears it was taken, and nothing is done again
        tx.execute("UPDATE fn.received SET repeats = repeats + 1 WHERE source = $1 AND key = $2", &[&name, &key]).await?;
    } else if let Some(function) = &function {
        start(&tx, &id, &name, function).await?;
    }
    tx.commit().await?;
    app.jobs.wake();
    Ok(Json(json!({"received": true})).into_response())
}
fn kind_of(text: String) -> Result<Kind> { serde_json::from_value(Value::String(text)).map_err(Error::internal) }
async fn start(client: &impl deadpool_postgres::GenericClient, id: &str, source: &str, function: &str) -> Result<Option<String>> {
    let job = Jobs::enqueue(client, &NewJob { started_by: format!("webhook:{source}"), ..NewJob::new(queue::KIND, function, json!({"received": id})) }).await?;
    client.execute("UPDATE fn.received SET job = $2 WHERE id = $1", &[&id, &job]).await?;
    Ok(job)
}
/// Written down without what it said, once a second at most for an address.
async fn refuse(app: &App, functions: &Functions, name: &str, why: &str, ip: &str) -> Result<()> {
    {
        let mut refused = lock(&functions.refused);
        refused.retain(|_, at| at.elapsed() < Duration::from_secs(1));
        if refused.contains_key(name) { return Ok(()); }
        refused.insert(name.into(), Instant::now());
    }
    app.db().await?.execute("INSERT INTO fn.received (id, source, ip, refused) VALUES ($1, $2, $3, $4)", &[&kernel::id(), &name, &ip, &why]).await?;
    Ok(())
}
/// What the function is given: the request as its sender made it, and the same thing read, as an event.
pub async fn given(app: &App, id: &str, mut trigger: Value) -> Result<Given> {
    let row = app.db().await?.query_opt("SELECT source, key, type, headers, body, at FROM fn.received WHERE id = $1", &[&id]).await?.ok_or_else(|| Error::not_found("The message is no longer kept."))?;
    let (source, headers, body): (String, Value, Vec<u8>) = (row.get(0), row.get(3), row.get(4));
    let data = contents(&body, headers["content-type"].as_str().unwrap_or_default());
    let event = json!({"id": row.get::<_, Option<String>>(1).unwrap_or_else(|| id.into()), "type": row.get::<_, String>(2), "time": row.get::<_, DateTime<Utc>>(5), "source": source, "data": data});
    trigger["name"] = source.into();
    let headers = headers.as_object().into_iter().flatten().filter_map(|(name, value)| Some((name.clone(), value.as_str()?.to_owned()))).collect();
    Ok(Given { headers, body: body.into(), event: Some(event), ..Given::json(&Value::Null, trigger) })
}
/// Lets go of old messages; one whose function has not run yet stays.
pub async fn sweep(app: &App) -> Result<()> {
    app.db().await?.execute("DELETE FROM fn.received r USING (SELECT id, row_number() OVER (PARTITION BY source, refused IS NOT NULL ORDER BY id DESC) AS n, refused IS NOT NULL AS refused, at FROM fn.received) o
        WHERE o.id = r.id AND (o.at < now() - interval '30 days' OR n > CASE WHEN o.refused THEN $1::bigint ELSE $2::bigint END) AND NOT EXISTS (SELECT 1 FROM pb.jobs j WHERE j.id = r.job AND j.state IN ('waiting', 'running'))",
        &[&KEPT_REFUSED, &KEPT]).await?;
    Ok(())
}

// ── /webhooks/v1/manage/incoming ──

#[derive(Deserialize)] pub struct New { name: String, #[serde(default)] options: Options, enabled: Option<bool>, kind: Kind, secret: Option<String>, function: Option<String> }
/// `null` takes the function away; leaving it out does not.
fn said<'de, D: Deserializer<'de>>(from: D) -> std::result::Result<Option<Option<String>>, D::Error> { Option::deserialize(from).map(Some) }
#[derive(Deserialize)] pub struct Change { options: Option<Options>, enabled: Option<bool>, kind: Option<Kind>, secret: Option<String>, #[serde(default, deserialize_with = "said")] function: Option<Option<String>> }
fn shown(app: &App) -> String {
    let base = format!("{}/webhooks/v1/", app.settings.public_url).replace('\'', "''").replace(['{', '}'], "");
    format!("jsonb_build_object('name', s.name, 'kind', s.kind, 'enabled', s.enabled, 'options', s.options, 'function', s.function, 'has_secret', s.sealed IS NOT NULL, 'url', '{base}' || s.name, 'created_at', s.created_at,
        'last_at', (SELECT r.at FROM fn.received r WHERE r.source = s.name ORDER BY r.id DESC LIMIT 1))")
}
async fn one(app: &App, name: &str) -> Result<Value> {
    Ok(app.db().await?.query_opt(&format!("SELECT {} FROM fn.sources s WHERE s.name = $1", shown(app)), &[&name]).await?.ok_or_else(|| Error::not_found(format!("No webhook called \"{name}\" is received here.")))?.get(0))
}
async fn fits(app: &App, kind: Kind, has_secret: bool, function: Option<&str>) -> Result<()> {
    if kind != Kind::None && !has_secret { return Err(Error::invalid("Give the secret the sender signs with.").code("secret_needed")); }
    if let Some(function) = function { of(app)?.find(app, function).await?; }
    Ok(())
}
fn word(kind: Kind) -> String { serde_json::to_value(kind).ok().and_then(|v| v.as_str().map(Into::into)).unwrap_or_default() }

#[derive(Deserialize)] pub struct Asked { q: Option<String> }
pub async fn list(State(app): State<Arc<App>>, _: Admin, Query(page): Query<Page>, Query(asked): Query<Asked>) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("position(lower($) IN s.name) > 0", asked.q);
    Ok(Json(page.of(&app.db().await?, &format!("SELECT s.name, {} AS row FROM fn.sources s WHERE {{}}", shown(&app)), "name", &filters).await?))
}
pub async fn create(State(app): State<Arc<App>>, ctx: Admin, Json(new): Json<New>) -> Result<(StatusCode, Json<Value>)> {
    names::name(&new.name)?;
    let secret = new.secret.map(|s| s.trim().to_owned()).filter(|s| !s.is_empty());
    let function = new.function.filter(|f| !f.is_empty());
    new.options.check(new.kind)?;
    fits(&app, new.kind, secret.is_some(), function.as_deref()).await?;
    let client = app.db().await?;
    let sealed = secret.map(|s| app.seal.seal("incoming webhook", s.as_bytes()));
    let made = client.execute("INSERT INTO fn.sources (name, kind, sealed, function, options, enabled) VALUES ($1, $2, $3, $4, $5, $6) ON CONFLICT DO NOTHING", &[&new.name, &word(new.kind), &sealed, &function, &json!(new.options), &new.enabled.unwrap_or(true)]).await?;
    if made == 0 { return Err(Error::conflict(format!("The name {} is taken.", new.name)).code("already_exists")); }
    audit(&client, &ctx, "incoming_webhook.created", &new.name, json!({"kind": new.kind, "function": function})).await?;
    Ok((StatusCode::CREATED, Json(one(&app, &new.name).await?)))
}
pub async fn get(State(app): State<Arc<App>>, _: Admin, Path(name): Path<String>) -> Result<Json<Value>> { Ok(Json(one(&app, &name).await?)) }
pub async fn change(State(app): State<Arc<App>>, ctx: Admin, Path(name): Path<String>, Json(new): Json<Change>) -> Result<Json<Value>> {
    let before = one(&app, &name).await?;
    let kind = match new.kind { Some(kind) => kind, None => kind_of(before["kind"].as_str().unwrap_or_default().into())? };
    let secret = new.secret.map(|s| s.trim().to_owned()).filter(|s| !s.is_empty());
    let function = match &new.function { Some(function) => function.clone().filter(|f| !f.is_empty()), None => before["function"].as_str().map(Into::into) };
    fits(&app, kind, secret.is_some() || before["has_secret"] == true, new.function.as_ref().and(function.as_deref())).await?;
    let options = new.options.unwrap_or_else(|| serde_json::from_value(before["options"].clone()).unwrap_or_default());
    options.check(kind)?;
    let client = app.db().await?;
    let sealed = secret.map(|s| app.seal.seal("incoming webhook", s.as_bytes()));
    client.execute("UPDATE fn.sources SET kind = $2, sealed = coalesce($3, sealed), function = $4, options = $5, enabled = coalesce($6, enabled) WHERE name = $1", &[&name, &word(kind), &sealed, &function, &json!(options), &new.enabled]).await?;
    audit(&client, &ctx, "incoming_webhook.changed", &name, json!({"kind": kind, "function": function, "new_secret": sealed.is_some()})).await?;
    Ok(Json(one(&app, &name).await?))
}
pub async fn remove(State(app): State<Arc<App>>, ctx: Admin, Path(name): Path<String>) -> Result<StatusCode> {
    one(&app, &name).await?;
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    tx.execute("UPDATE pb.jobs j SET state = 'cancelled', finished_at = now() FROM fn.received r WHERE r.source = $1 AND r.job = j.id AND j.state = 'waiting'", &[&name]).await?;
    tx.execute("DELETE FROM fn.sources WHERE name = $1", &[&name]).await?;
    audit(&tx, &ctx, "incoming_webhook.deleted", &name, json!({})).await?;
    tx.commit().await?;
    Ok(StatusCode::NO_CONTENT)
}

// ── /webhooks/v1/manage/received ──

const STATE: &str = "CASE WHEN r.refused IS NOT NULL THEN 'refused' ELSE coalesce(j.state, 'received') END";
fn received_row() -> String {
    format!("jsonb_build_object('id', r.id, 'source', r.source, 'event', nullif(r.type, ''), 'state', {STATE}, 'error', coalesce(r.refused, j.error), 'ip', nullif(r.ip, ''), 'at', r.at, 'size', length(r.body), 'repeats', r.repeats, 'run', r.job)")
}
#[derive(Deserialize)] pub struct Which { source: Option<String>, state: Option<String> }
pub async fn received(State(app): State<Arc<App>>, _: Admin, Query(page): Query<Page>, Query(which): Query<Which>) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("r.source = $", which.source);
    filters.add(&format!("{STATE} = $"), which.state);
    Ok(Json(page.of(&app.db().await?, &format!("SELECT r.id, {} AS row FROM fn.received r LEFT JOIN pb.jobs j ON j.id = r.job WHERE {{}}", received_row()), "id DESC", &filters).await?))
}
pub async fn message(State(app): State<Arc<App>>, _: Admin, Path(id): Path<String>) -> Result<Json<Value>> {
    let sql = format!("SELECT {}, r.headers, r.body FROM fn.received r LEFT JOIN pb.jobs j ON j.id = r.job WHERE r.id = $1", received_row());
    let row = app.db().await?.query_opt(&sql, &[&id]).await?.ok_or_else(|| Error::not_found("There is no such message. Only the latest are kept."))?;
    let (mut out, headers, body): (Value, Value, Vec<u8>) = (row.get(0), row.get(1), row.get(2));
    out["body"] = if body.is_empty() { Value::Null } else { contents(&body, headers["content-type"].as_str().unwrap_or_default()) };
    out["raw"] = String::from_utf8_lossy(&body).into();
    out["headers"] = headers;
    Ok(Json(out))
}
/// Runs the function its address has now with the message, once more.
pub async fn replay(State(app): State<Arc<App>>, ctx: Admin, Path(id): Path<String>) -> Result<(StatusCode, Json<Value>)> {
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let row = tx.query_opt("SELECT s.name, s.function, r.refused IS NOT NULL, coalesce(j.state IN ('waiting', 'running'), false) FROM fn.received r JOIN fn.sources s ON s.name = r.source LEFT JOIN pb.jobs j ON j.id = r.job WHERE r.id = $1 FOR UPDATE OF r", &[&id]).await?
        .filter(|row| !row.get::<_, bool>(2)).ok_or_else(|| Error::not_found("There is no such message, or it was refused."))?;
    if row.get(3) { return Err(Error::conflict("It is still waiting or running.").code("not_finished")); }
    let function = row.get::<_, Option<String>>(1).ok_or_else(|| Error::conflict("Choose a function for this webhook first.").code("no_function"))?;
    let job = start(&tx, &id, row.get(0), &function).await?;
    audit(&tx, &ctx, "received.replayed", &id, json!({"as": job})).await?;
    tx.commit().await?;
    app.jobs.wake();
    Ok((StatusCode::ACCEPTED, Json(json!({"id": job}))))
}
