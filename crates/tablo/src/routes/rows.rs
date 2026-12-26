//! `/rest/v1/{table}` and `/rest/v1/{table}/{id}`: the rows of a table.

use std::{sync::Arc, time::Instant};

use axum::{
    body::Bytes,
    extract::{Path, Query, State},
    http::StatusCode,
    response::Response,
};
use kernel::{App, Ctx, Result, trace};
use serde_json::Value;

use crate::{
    query::{address::RowQuery, builder::QueryBuilder, cursor, list, one},
    store::{
        execute::{query_one_row, query_text},
        json::{json_response, read_json},
    },
    write::{create, delete, fields, update},
};

/// The options of an address in the order they came. A name may come twice, so this is no map.
pub(crate) type Pairs = Query<Vec<(String, String)>>;

/// `GET /{table}`: a page of rows. With `?cursor=` the answer has `next` and no `page`.
pub async fn list(
    State(app): State<Arc<App>>,
    ctx: Ctx,
    Path(name): Path<String>,
    Query(query): Pairs,
) -> Result<Response> {
    let (catalog, ask) = (app.catalog(), RowQuery::read(&query)?);
    let table = catalog.table(&name)?;
    let mut asking = QueryBuilder::new(&catalog, &ctx);
    let sql = list::list_rows(&mut asking, table, &ask)?;
    let client = app.db().await?;
    let row = query_one_row(&client, &sql, &asking).await?;
    let (data, found, counted, last): (String, i64, Option<i64>, Option<String>) =
        (row.get(0), row.get(1), row.get(2), row.get(3));
    let number = |n: Option<i64>| n.map_or("null".to_owned(), |n| n.to_string());
    Ok(json_response(
        StatusCode::OK,
        match &ask.cursor {
            Some(_) => {
                let next = last
                    .filter(|_| found == ask.per_page)
                    .map_or("null".to_owned(), |l| {
                        format!("\"{}\"", cursor::encode_cursor(&l))
                    });
                format!(
                    "{{\"data\":{data},\"per_page\":{},\"total\":{},\"next\":{next}}}",
                    ask.per_page,
                    number(counted)
                )
            }
            None => {
                // the last page tells how many there are without counting
                let total = counted.or_else(|| {
                    (found < ask.per_page && (found > 0 || ask.page == 1))
                        .then(|| (ask.page - 1) * ask.per_page + found)
                });
                format!(
                    "{{\"data\":{data},\"page\":{},\"per_page\":{},\"total\":{}}}",
                    ask.page,
                    ask.per_page,
                    number(total)
                )
            }
        },
    ))
}

/// `GET /{table}/{id}`: one row. One the caller may not see is one that is not there.
pub async fn one(
    State(app): State<Arc<App>>,
    ctx: Ctx,
    Path((name, id)): Path<(String, String)>,
    Query(query): Pairs,
) -> Result<Response> {
    let (catalog, ask) = (app.catalog(), RowQuery::read(&query)?);
    let mut asking = QueryBuilder::new(&catalog, &ctx);
    let sql = one::get_row(&mut asking, catalog.table(&name)?, &id, &ask)?;
    Ok(json_response(
        StatusCode::OK,
        one::or_missing(query_text(&app.db().await?, &sql, &asking).await?)?,
    ))
}

/// `POST /{table}`: makes one row from an object, or many from a list. All of them, or none.
pub async fn create(
    State(app): State<Arc<App>>,
    ctx: Ctx,
    Path(name): Path<String>,
    Query(query): Pairs,
    body: Bytes,
) -> Result<Response> {
    let (catalog, ask) = (app.catalog(), RowQuery::read(&query)?);
    let table = catalog.table(&name)?;
    let (rows, many) = match read_json(&body)? {
        Value::Array(list) => (
            list.into_iter()
                .map(fields::one_record)
                .collect::<Result<Vec<_>>>()?,
            true,
        ),
        one => (vec![fields::one_record(one)?], false),
    };
    if rows.is_empty() {
        return Ok(json_response(StatusCode::CREATED, "[]".into()));
    }
    let mut asking = QueryBuilder::new(&catalog, &ctx);
    let sql = create::insert_rows(&mut asking, table, rows, &ask)?;
    let client = app.db().await?;
    let began = Instant::now();
    let made = client
        .query(&client.prepare_cached(&sql).await?, &asking.params.refs())
        .await;
    trace::query(
        "data",
        &sql,
        began,
        made.as_ref().ok().map(Vec::len),
        made.is_ok(),
    );
    let made: Vec<String> = made?.iter().map(|r| r.get(0)).collect();
    if table.settings.events {
        app.events.wake();
    }
    Ok(json_response(
        StatusCode::CREATED,
        if many {
            format!("[{}]", made.join(","))
        } else {
            made.into_iter().next().unwrap_or_else(|| "null".into())
        },
    ))
}

/// `PATCH /{table}/{id}`: changes the fields that were sent.
pub async fn change(
    state: State<Arc<App>>,
    ctx: Ctx,
    path: Path<(String, String)>,
    query: Pairs,
    body: Bytes,
) -> Result<Response> {
    save(state, ctx, path, query, body, false).await
}

/// `PUT /{table}/{id}`: the row as it was sent. What is left out goes back to its default.
pub async fn replace(
    state: State<Arc<App>>,
    ctx: Ctx,
    path: Path<(String, String)>,
    query: Pairs,
    body: Bytes,
) -> Result<Response> {
    save(state, ctx, path, query, body, true).await
}

/// What `PATCH` and `PUT` share. A body that asks for no change gives the row back as it is.
async fn save(
    State(app): State<Arc<App>>,
    ctx: Ctx,
    Path((name, id)): Path<(String, String)>,
    Query(query): Pairs,
    body: Bytes,
    whole: bool,
) -> Result<Response> {
    let (catalog, ask) = (app.catalog(), RowQuery::read(&query)?);
    let table = catalog.table(&name)?;
    let mut asking = QueryBuilder::new(&catalog, &ctx);
    let Some(sql) = update::update_row(
        &mut asking,
        table,
        &id,
        fields::one_record(read_json(&body)?)?,
        whole,
        &ask,
    )?
    else {
        let mut asking = QueryBuilder::new(&catalog, &ctx);
        let sql = one::get_row(&mut asking, table, &id, &ask)?;
        return Ok(json_response(
            StatusCode::OK,
            one::or_missing(query_text(&app.db().await?, &sql, &asking).await?)?,
        ));
    };
    let row = one::or_missing(query_text(&app.db().await?, &sql, &asking).await?)?;
    if table.settings.events {
        app.events.wake();
    }
    Ok(json_response(StatusCode::OK, row))
}

/// `DELETE /{table}/{id}`: deletes a row.
pub async fn remove(
    State(app): State<Arc<App>>,
    ctx: Ctx,
    Path((name, id)): Path<(String, String)>,
) -> Result<StatusCode> {
    let catalog = app.catalog();
    let table = catalog.table(&name)?;
    let mut asking = QueryBuilder::new(&catalog, &ctx);
    let sql = delete::delete_row(&mut asking, table, &id)?;
    one::or_missing(query_text(&app.db().await?, &sql, &asking).await?)?;
    if table.settings.events {
        app.events.wake();
    }
    Ok(StatusCode::NO_CONTENT)
}
