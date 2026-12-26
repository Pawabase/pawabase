//! Several changes that all happen, or none of them.

use std::sync::Arc;
use axum::{Json, extract::State, http::StatusCode, response::Response};
use kernel::{App, Ctx, Error, Result};
use serde::Deserialize;
use serde_json::Value;
use crate::{ask::Ask, read::{self, Asking}, rows::{ask_one, json}, write};

const MOST: usize = 100;

#[derive(Deserialize)]
pub struct Step { method: String, table: String, id: Option<Value>, data: Option<Value> }

pub async fn run(State(app): State<Arc<App>>, ctx: Ctx, Json(steps): Json<Vec<Step>>) -> Result<Response> {
    if steps.is_empty() || steps.len() > MOST { return Err(Error::invalid(format!("Send 1 to {MOST} changes."))); }
    let catalog = app.catalog();
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let (mut answers, ask, mut events) = (Vec::with_capacity(steps.len()), Ask::default(), false);
    for (i, step) in steps.into_iter().enumerate() {
        let here = |mut e: Error| { e.message = format!("Change {}: {}", i + 1, e.message); e };
        let table = catalog.table(&step.table).map_err(here)?;
        events |= table.settings.events;
        let id = step.id.map(|id| id.as_str().map_or_else(|| id.to_string(), str::to_owned));
        let id = || id.clone().ok_or_else(|| here(Error::invalid("It needs the record's id.")));
        let data = || write::record(step.data.clone().unwrap_or_default()).map_err(here);
        let mut asking = Asking::new(&catalog, &ctx);
        let sql = match step.method.to_ascii_uppercase().as_str() {
            "POST" => write::create(&mut asking, table, vec![data()?], &ask),
            "PATCH" => match write::update(&mut asking, table, &id()?, data()?, false, &ask).map_err(here)? { Some(sql) => Ok(sql), None => { asking = Asking::new(&catalog, &ctx); read::get(&mut asking, table, &id()?, &ask) } },
            "DELETE" => write::delete(&mut asking, table, &id()?),
            _ => Err(Error::invalid("A change is POST, PATCH or DELETE.")),
        }.map_err(here)?;
        let row = ask_one(&tx, &sql, &asking).await.and_then(write::not_found).map_err(here)?;
        answers.push(if row.is_empty() { "null".to_owned() } else { row });
    }
    tx.commit().await?;
    if events { app.events.wake(); }
    Ok(json(StatusCode::OK, format!("{{\"data\":[{}]}}", answers.join(","))))
}
