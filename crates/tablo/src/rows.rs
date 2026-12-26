//! `/rest/v1/{table}`.

use std::{sync::Arc, time::Instant};
use axum::{Json, Router, body::{Body, Bytes}, extract::{Path, Query, State}, http::{StatusCode, header::CONTENT_TYPE}, response::Response, routing::{get, post}};
use deadpool_postgres::GenericClient;
use kernel::{App, trace, Ctx, Error, Result, catalog::{Operation, Table}, policy::{Kind, Where, ident}};
use serde::Deserialize;
use serde_json::Value;
use crate::{ask::{Ask, filter}, batch, read::{self, Asking, clause}, write};

type Pairs = Query<Vec<(String, String)>>;

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        .route("/batch", post(batch::run))
        .route("/{table}", get(list).post(create))
        .route("/{table}/similar", post(similar))
        .route("/{table}/{id}", get(one).patch(change).put(replace).delete(remove))
}
pub fn json(status: StatusCode, body: String) -> Response { Response::builder().status(status).header(CONTENT_TYPE, "application/json").body(Body::from(body)).unwrap_or_default() }

pub async fn ask_one(client: &impl GenericClient, sql: &str, asking: &Asking<'_>) -> Result<Option<String>> {
    let began = Instant::now();
    let found = client.query_opt(&client.prepare_cached(sql).await?, &asking.params.refs()).await;
    trace::query("data", sql, began, found.as_ref().ok().map(|r| usize::from(r.is_some())), found.is_ok());
    Ok(found?.map(|r| r.get(0)))
}
async fn ask_row(client: &impl GenericClient, sql: &str, asking: &Asking<'_>) -> Result<tokio_postgres::Row> {
    let began = Instant::now();
    let found = client.query_one(&client.prepare_cached(sql).await?, &asking.params.refs()).await;
    trace::query("data", sql, began, found.as_ref().ok().map(|_| 1), found.is_ok());
    Ok(found?)
}

async fn list(State(app): State<Arc<App>>, ctx: Ctx, Path(name): Path<String>, Query(query): Pairs) -> Result<Response> {
    let (catalog, ask) = (app.catalog(), Ask::read(&query)?);
    let table = catalog.table(&name)?;
    let mut asking = Asking::new(&catalog, &ctx);
    let sql = read::list(&mut asking, table, &ask)?;
    let client = app.db().await?;
    let row = ask_row(&client, &sql, &asking).await?;
    let (data, found, counted, last): (String, i64, Option<i64>, Option<String>) = (row.get(0), row.get(1), row.get(2), row.get(3));
    let number = |n: Option<i64>| n.map_or("null".to_owned(), |n| n.to_string());
    Ok(json(StatusCode::OK, match &ask.cursor {
        Some(_) => { let next = last.filter(|_| found == ask.per_page).map_or("null".to_owned(), |l| format!("\"{}\"", read::cursor(&l))); format!("{{\"data\":{data},\"per_page\":{},\"total\":{},\"next\":{next}}}", ask.per_page, number(counted)) }
        None => {
            // the last page tells how many there are without counting
            let total = counted.or_else(|| (found < ask.per_page && (found > 0 || ask.page == 1)).then(|| (ask.page - 1) * ask.per_page + found));
            format!("{{\"data\":{data},\"page\":{},\"per_page\":{},\"total\":{}}}", ask.page, ask.per_page, number(total))
        }
    }))
}
async fn one(State(app): State<Arc<App>>, ctx: Ctx, Path((name, id)): Path<(String, String)>, Query(query): Pairs) -> Result<Response> {
    let (catalog, ask) = (app.catalog(), Ask::read(&query)?);
    let mut asking = Asking::new(&catalog, &ctx);
    let sql = read::get(&mut asking, catalog.table(&name)?, &id, &ask)?;
    Ok(json(StatusCode::OK, write::not_found(ask_one(&app.db().await?, &sql, &asking).await?)?))
}
async fn create(State(app): State<Arc<App>>, ctx: Ctx, Path(name): Path<String>, Query(query): Pairs, body: Bytes) -> Result<Response> {
    let (catalog, ask) = (app.catalog(), Ask::read(&query)?);
    let table = catalog.table(&name)?;
    let (rows, many) = match read_json(&body)? { Value::Array(list) => (list.into_iter().map(write::record).collect::<Result<Vec<_>>>()?, true), one => (vec![write::record(one)?], false) };
    if rows.is_empty() { return Ok(json(StatusCode::CREATED, "[]".into())); }
    let mut asking = Asking::new(&catalog, &ctx);
    let sql = write::create(&mut asking, table, rows, &ask)?;
    let client = app.db().await?;
    let began = Instant::now();
    let made = client.query(&client.prepare_cached(&sql).await?, &asking.params.refs()).await;
    trace::query("data", &sql, began, made.as_ref().ok().map(Vec::len), made.is_ok());
    let made: Vec<String> = made?.iter().map(|r| r.get(0)).collect();
    if table.settings.events { app.events.wake(); }
    Ok(json(StatusCode::CREATED, if many { format!("[{}]", made.join(",")) } else { made.into_iter().next().unwrap_or_else(|| "null".into()) }))
}
async fn change(state: State<Arc<App>>, ctx: Ctx, path: Path<(String, String)>, query: Pairs, body: Bytes) -> Result<Response> { save(state, ctx, path, query, body, false).await }
async fn replace(state: State<Arc<App>>, ctx: Ctx, path: Path<(String, String)>, query: Pairs, body: Bytes) -> Result<Response> { save(state, ctx, path, query, body, true).await }
async fn save(State(app): State<Arc<App>>, ctx: Ctx, Path((name, id)): Path<(String, String)>, Query(query): Pairs, body: Bytes, whole: bool) -> Result<Response> {
    let (catalog, ask) = (app.catalog(), Ask::read(&query)?);
    let table = catalog.table(&name)?;
    let mut asking = Asking::new(&catalog, &ctx);
    let Some(sql) = write::update(&mut asking, table, &id, write::record(read_json(&body)?)?, whole, &ask)? else {
        let mut asking = Asking::new(&catalog, &ctx);
        let sql = read::get(&mut asking, table, &id, &ask)?;
        return Ok(json(StatusCode::OK, write::not_found(ask_one(&app.db().await?, &sql, &asking).await?)?));
    };
    let row = write::not_found(ask_one(&app.db().await?, &sql, &asking).await?)?;
    if table.settings.events { app.events.wake(); }
    Ok(json(StatusCode::OK, row))
}
async fn remove(State(app): State<Arc<App>>, ctx: Ctx, Path((name, id)): Path<(String, String)>) -> Result<StatusCode> {
    let catalog = app.catalog();
    let table = catalog.table(&name)?;
    let mut asking = Asking::new(&catalog, &ctx);
    let sql = write::delete(&mut asking, table, &id)?;
    write::not_found(ask_one(&app.db().await?, &sql, &asking).await?)?;
    if table.settings.events { app.events.wake(); }
    Ok(StatusCode::NO_CONTENT)
}
pub fn read_json(body: &[u8]) -> Result<Value> { serde_json::from_slice(body).map_err(|e| Error::invalid(format!("The body is not JSON: {e}")).code("invalid_json")) }

#[derive(Deserialize)]
struct Similar { vector: Option<Vec<f64>>, text: Option<String>, field: Option<String>, #[serde(default)] metric: Option<String>, limit: Option<i64>, max_distance: Option<f64> }
/// The rows whose vector is closest to one given.
async fn similar(State(app): State<Arc<App>>, ctx: Ctx, Path(name): Path<String>, Query(query): Pairs, Json(body): Json<Similar>) -> Result<Response> {
    let (catalog, ask) = (app.catalog(), Ask::read(&query)?);
    let table = catalog.table(&name)?;
    let vectors = |t: &Table| t.columns.iter().filter(|c| c.ty.starts_with("vector")).map(|c| c.name.clone()).collect::<Vec<_>>();
    let field = body.field.or_else(|| vectors(table).into_iter().next()).filter(|f| vectors(table).contains(f)).ok_or_else(|| Error::invalid(format!("{} has no vector field by that name.", table.name)))?;
    let Some(vector) = body.vector else { return Err(Error::invalid(if body.text.is_some() { "Turn the text into a vector first, and send that." } else { "Send a vector." })) };
    if vector.is_empty() || vector.len() > 16_000 || vector.iter().any(|v| !v.is_finite()) { return Err(Error::invalid("That is not a vector.")); }
    let metric = body.metric.as_deref().unwrap_or("cosine");
    let sign = match metric { "cosine" => "<=>", "l2" => "<->", "ip" => "<#>", _ => return Err(Error::invalid("The metric is cosine, l2 or ip.")) };
    let mut asking = Asking::new(&catalog, &ctx);
    let mut wheres = match asking.allowed(table, Operation::List, "t")? { Where::All => vec![], Where::None => return Err(asking.refused()), Where::If(sql) => vec![sql] };
    crate::ask::field(table, &field, asking.service)?;
    for one in &ask.filters { wheres.push(filter(table, "t", one, asking.service, &mut asking.params)?); }
    let place = asking.params.text(Value::from(vector).to_string());
    let distance = format!("(t.{} {sign} ({place})::vector)", ident(&field));
    wheres.push(format!("t.{} IS NOT NULL", ident(&field)));
    if let Some(most) = body.max_distance { let place = asking.params.text(most.to_string()); wheres.push(format!("{distance} <= ({place})::float8")); }
    let shown: Vec<String> = table.columns.iter().filter(|c| Kind::of(&c.ty) != Kind::Other || !c.ty.starts_with("vector")).filter(|c| asking.service || !table.settings.hidden.contains(&c.name)).map(|c| c.name.clone()).collect();
    let fields: Vec<String> = shown.iter().map(|f| format!("t.{}", ident(f))).chain([format!("{distance} AS distance")]).collect();
    let sql = format!("SELECT coalesce(json_agg(row_to_json(r)), '[]'::json)::text, count(*) FROM (SELECT {} FROM public.{} t{} ORDER BY {distance} LIMIT {}) r", fields.join(", "), ident(&table.name), clause(&wheres), body.limit.unwrap_or(10).clamp(1, 200));
    let client = app.db().await?;
    let row = ask_row(&client, &sql, &asking).await?;
    Ok(json(StatusCode::OK, format!("{{\"data\":{},\"metric\":\"{metric}\",\"count\":{}}}", row.get::<_, String>(0), row.get::<_, i64>(1))))
}
