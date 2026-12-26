//! What starts functions: events and schedules.

use std::sync::Arc;
use axum::{Json, extract::{Path, Query, State}, http::StatusCode};
use chrono::{DateTime, Utc};
use kernel::{Admin, App, Error, Result, app::audit, jobs::{Jobs, NewJob}};
use serde::Deserialize;
use serde_json::{Value, json};
use crate::{names, page::{Filters, Page}, queue::KIND, schedule, state::{LISTENING, of}};

const SHOWN: &str = "jsonb_build_object('id', t.id, 'function', t.function, 'kind', t.kind, 'event', t.event, 'cron', t.cron, 'every', t.every, 'timezone', t.timezone, 'data', t.data, 'enabled', t.enabled, 'next_at', CASE WHEN t.enabled THEN t.next_at END,
    'created_at', t.created_at, 'last_run', (SELECT jsonb_build_object('id', j.id, 'state', j.state, 'at', j.created_at, 'error', j.error) FROM pb.jobs j WHERE j.id = t.last_job))";
/// `every` as people write it: a number of seconds, or `90s`, `5m`, `2h`, `1d`.
#[derive(Clone, Deserialize)]
#[serde(untagged)]
pub enum Every { Seconds(i32), Text(String) }
impl Every {
    fn seconds(&self) -> Result<i32> {
        let seconds = match self {
            Self::Seconds(n) => Some(*n),
            Self::Text(text) => {
                let text = text.trim();
                let (number, unit) = text.split_at(text.find(|c: char| !c.is_ascii_digit()).unwrap_or(text.len()));
                let unit = match unit.trim() { "" | "s" => Some(1), "m" => Some(60), "h" => Some(3600), "d" => Some(86400), _ => None };
                number.parse::<i32>().ok().zip(unit).and_then(|(n, unit)| n.checked_mul(unit))
            }
        };
        seconds.filter(|s| (schedule::SHORTEST..=schedule::LONGEST).contains(s)).ok_or_else(|| Error::invalid(format!("Say how often, from every {} seconds to every 31 days: 30s, 5m, 2h, 1d.", schedule::SHORTEST)).code("invalid_every"))
    }
}
fn shown(mut row: Value) -> Value {
    if let Some(s) = row["every"].as_i64() { row["every"] = [(86400, "d"), (3600, "h"), (60, "m")].iter().find(|(unit, _)| s % unit == 0).map_or_else(|| format!("{s}s"), |(unit, name)| format!("{}{name}", s / unit)).into(); }
    row
}
fn page(mut list: Value) -> Value { if let Some(rows) = list["data"].as_array_mut() { for row in rows { *row = shown(row.take()); } } list }

pub async fn list(State(app): State<Arc<App>>, _: Admin, Path(name): Path<String>, Query(asked): Query<Page>) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("t.function = $", Some(name));
    Ok(Json(page(asked.of(&app.db().await?, &format!("SELECT t.id, {SHOWN} AS row FROM fn.triggers t WHERE {{}}"), "id", &filters).await?)))
}
#[derive(Deserialize)] pub struct Which { function: Option<String>, enabled: Option<bool> }
pub async fn schedules(State(app): State<Arc<App>>, _: Admin, Query(asked): Query<Page>, Query(which): Query<Which>) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.also("t.kind = 'schedule'");
    filters.add("t.function = $", which.function);
    filters.add("t.enabled = $", which.enabled);
    Ok(Json(page(asked.of(&app.db().await?, &format!("SELECT t.id, t.next_at, t.enabled, {SHOWN} AS row FROM fn.triggers t WHERE {{}}"), "enabled DESC, next_at, id", &filters).await?)))
}
async fn one(app: &App, name: &str, id: &str) -> Result<Value> {
    Ok(shown(app.db().await?.query_opt(&format!("SELECT {SHOWN} FROM fn.triggers t WHERE t.id = $1 AND t.function = $2"), &[&id, &name]).await?.ok_or_else(|| Error::not_found("There is no such trigger."))?.get(0)))
}

#[derive(Deserialize)] pub struct Asked { kind: Option<String>, event: Option<String>, cron: Option<String>, every: Option<Every>, timezone: Option<String>, data: Option<Value>, enabled: Option<bool> }
/// A whole trigger, checked.
struct Plan { event: Option<String>, cron: Option<String>, every: Option<i32>, timezone: String, next_at: Option<DateTime<Utc>> }
impl Plan {
    fn event(event: Option<String>) -> Result<Self> {
        let event = event.ok_or_else(|| Error::invalid("Say which event starts it.").code("invalid_event"))?;
        names::events(&event)?;
        Ok(Self { event: Some(event), cron: None, every: None, timezone: "UTC".into(), next_at: None })
    }
    fn schedule(cron: Option<String>, every: Option<i32>, timezone: String) -> Result<Self> {
        if cron.is_some() == every.is_some() { return Err(Error::invalid("Send either cron or every.").code("invalid_schedule")); }
        schedule::zone(&timezone)?;
        let next_at = Some(schedule::next(cron.as_deref(), every, &timezone, None, Utc::now())?);
        Ok(Self { event: None, cron, every, timezone, next_at })
    }
}
pub async fn create(State(app): State<Arc<App>>, ctx: Admin, Path(name): Path<String>, Json(asked): Json<Asked>) -> Result<(StatusCode, Json<Value>)> {
    let functions = of(&app)?;
    functions.find(&app, &name).await?;
    let every = asked.every.as_ref().map(Every::seconds).transpose()?;
    let kind = asked.kind.unwrap_or_else(|| if asked.event.is_some() { "event" } else { "schedule" }.into());
    let plan = match kind.as_str() {
        "event" => Plan::event(asked.event)?,
        "schedule" => Plan::schedule(asked.cron, every, asked.timezone.unwrap_or_else(|| "UTC".into()))?,
        _ => return Err(Error::invalid("A trigger is an event or a schedule.").code("invalid_trigger")),
    };
    let (id, client) = (kernel::id(), app.db().await?);
    client.execute("INSERT INTO fn.triggers (id, function, kind, event, cron, every, timezone, data, enabled, next_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)",
        &[&id, &name, &kind, &plan.event, &plan.cron, &plan.every, &plan.timezone, &asked.data, &asked.enabled.unwrap_or(true), &plan.next_at]).await?;
    audit(&client, &ctx, "trigger.created", &name, json!({"event": plan.event, "cron": plan.cron, "every": plan.every})).await?;
    functions.changed(&app, LISTENING).await?;
    Ok((StatusCode::CREATED, Json(one(&app, &name, &id).await?)))
}
pub async fn change(State(app): State<Arc<App>>, ctx: Admin, Path((name, id)): Path<(String, String)>, Json(asked): Json<Asked>) -> Result<Json<Value>> {
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let row = tx.query_opt("SELECT kind, event, cron, every, timezone FROM fn.triggers WHERE id = $1 AND function = $2 FOR UPDATE", &[&id, &name]).await?.ok_or_else(|| Error::not_found("There is no such trigger."))?;
    let every = asked.every.as_ref().map(Every::seconds).transpose()?;
    let plan = if row.get::<_, &str>(0) == "event" { Plan::event(asked.event.or(row.get(1)))? } else {
        let (cron, every) = match (asked.cron, every) { (None, None) => (row.get(2), row.get(3)), given => given };
        Plan::schedule(cron, every, asked.timezone.unwrap_or_else(|| row.get(4)))?
    };
    tx.execute("UPDATE fn.triggers SET event = $2, cron = $3, every = $4, timezone = $5, data = coalesce($6, data), enabled = coalesce($7, enabled), next_at = $8 WHERE id = $1",
        &[&id, &plan.event, &plan.cron, &plan.every, &plan.timezone, &asked.data, &asked.enabled, &plan.next_at]).await?;
    audit(&tx, &ctx, "trigger.changed", &name, json!({"event": plan.event, "cron": plan.cron, "every": plan.every, "enabled": asked.enabled})).await?;
    tx.commit().await?;
    of(&app)?.changed(&app, LISTENING).await?;
    Ok(Json(one(&app, &name, &id).await?))
}
pub async fn remove(State(app): State<Arc<App>>, ctx: Admin, Path((name, id)): Path<(String, String)>) -> Result<StatusCode> {
    let client = app.db().await?;
    if client.execute("DELETE FROM fn.triggers WHERE id = $1 AND function = $2", &[&id, &name]).await? == 0 { return Err(Error::not_found("There is no such trigger.")); }
    audit(&client, &ctx, "trigger.deleted", &name, json!({"id": id})).await?;
    of(&app)?.changed(&app, LISTENING).await?;
    Ok(StatusCode::NO_CONTENT)
}
/// Runs a schedule now, beside its own times.
pub async fn run(State(app): State<Arc<App>>, ctx: Admin, Path((name, id)): Path<(String, String)>) -> Result<(StatusCode, Json<Value>)> {
    let client = app.db().await?;
    let row = client.query_opt("SELECT kind, data FROM fn.triggers WHERE id = $1 AND function = $2", &[&id, &name]).await?.ok_or_else(|| Error::not_found("There is no such trigger."))?;
    if row.get::<_, &str>(0) != "schedule" { return Err(Error::conflict("Only a schedule can be run by hand. Send its event instead.").code("not_a_schedule")); }
    let job = Jobs::enqueue(&client, &NewJob { started_by: "schedule".into(), ..NewJob::new(KIND, &name, json!({"data": row.get::<_, Option<Value>>(1), "schedule": id})) }).await?;
    audit(&client, &ctx, "trigger.run", &name, json!({"id": id})).await?;
    app.jobs.wake();
    Ok((StatusCode::ACCEPTED, Json(json!({"id": job}))))
}
