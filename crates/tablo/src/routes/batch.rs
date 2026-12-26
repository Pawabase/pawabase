//! `/rest/v1/batch`: several changes that all happen, or none of them.

use std::sync::Arc;

use axum::{Json, extract::State, http::StatusCode, response::Response};
use kernel::{App, Ctx, Error, Result};
use serde::Deserialize;
use serde_json::Value;

use crate::{
    query::{address::RowQuery, builder::QueryBuilder, one},
    store::{execute::query_text, json::json_response},
    write::{create, delete, fields, update},
};

/// Changes in one request.
const MOST_STEPS: usize = 100;

/// One change: `POST`, `PATCH` or `DELETE`, to which table, and to which row.
#[derive(Deserialize)]
pub struct BatchStep {
    method: String,
    table: String,
    id: Option<Value>,
    data: Option<Value>,
}

/// `POST /batch`: does the changes in their order, in one transaction. The first that fails
/// undoes them all, and the error says which it was.
pub async fn run(
    State(app): State<Arc<App>>,
    ctx: Ctx,
    Json(steps): Json<Vec<BatchStep>>,
) -> Result<Response> {
    if steps.is_empty() || steps.len() > MOST_STEPS {
        return Err(Error::invalid(format!("Send 1 to {MOST_STEPS} changes.")));
    }
    let catalog = app.catalog();
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    let (mut answers, ask, mut events) =
        (Vec::with_capacity(steps.len()), RowQuery::default(), false);
    for (i, step) in steps.into_iter().enumerate() {
        let here = |mut e: Error| {
            e.message = format!("Change {}: {}", i + 1, e.message);
            e
        };
        let table = catalog.table(&step.table).map_err(here)?;
        events |= table.settings.events;
        let id = step
            .id
            .map(|id| id.as_str().map_or_else(|| id.to_string(), str::to_owned));
        let id = || {
            id.clone()
                .ok_or_else(|| here(Error::invalid("It needs the record's id.")))
        };
        let data = || fields::one_record(step.data.clone().unwrap_or_default()).map_err(here);
        let mut asking = QueryBuilder::new(&catalog, &ctx);
        let sql = match step.method.to_ascii_uppercase().as_str() {
            "POST" => create::insert_rows(&mut asking, table, vec![data()?], &ask),
            "PATCH" => match update::update_row(&mut asking, table, &id()?, data()?, false, &ask)
                .map_err(here)?
            {
                Some(sql) => Ok(sql),
                None => {
                    asking = QueryBuilder::new(&catalog, &ctx);
                    one::get_row(&mut asking, table, &id()?, &ask)
                }
            },
            "DELETE" => delete::delete_row(&mut asking, table, &id()?),
            _ => Err(Error::invalid("A change is POST, PATCH or DELETE.")),
        }
        .map_err(here)?;
        let row = query_text(&tx, &sql, &asking)
            .await
            .and_then(one::or_missing)
            .map_err(here)?;
        answers.push(if row.is_empty() {
            "null".to_owned()
        } else {
            row
        });
    }
    tx.commit().await?;
    if events {
        app.events.wake();
    }
    Ok(json_response(
        StatusCode::OK,
        format!("{{\"data\":[{}]}}", answers.join(",")),
    ))
}
