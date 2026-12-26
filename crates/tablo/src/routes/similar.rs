//! `/rest/v1/{table}/similar`: the rows whose vector is closest to one given.

use std::sync::Arc;

use axum::{
    Json,
    extract::{Path, Query, State},
    http::StatusCode,
    response::Response,
};
use kernel::{
    App, Ctx, Error, Result,
    catalog::{Operation, Table},
    policy::{Kind, Where, ident},
};
use serde::Deserialize;
use serde_json::Value;

use crate::{
    query::{
        address::RowQuery,
        builder::QueryBuilder,
        filter::{filter_sql, visible_field},
        list::where_clause,
    },
    routes::rows::Pairs,
    store::{execute::query_one_row, json::json_response},
};

/// A vector, and how far from it to look.
#[derive(Deserialize)]
pub struct SimilarRequest {
    vector: Option<Vec<f64>>,
    text: Option<String>,
    field: Option<String>,
    #[serde(default)]
    metric: Option<String>,
    limit: Option<i64>,
    max_distance: Option<f64>,
}

/// `POST /{table}/similar`: the rows whose vector is closest to one given.
///
/// It lists rows, so the policy for listing holds. The vectors themselves are not sent back:
/// they are large, and nobody reads them.
pub async fn similar(
    State(app): State<Arc<App>>,
    ctx: Ctx,
    Path(name): Path<String>,
    Query(query): Pairs,
    Json(body): Json<SimilarRequest>,
) -> Result<Response> {
    let (catalog, ask) = (app.catalog(), RowQuery::read(&query)?);
    let table = catalog.table(&name)?;
    let vectors = |t: &Table| {
        t.columns
            .iter()
            .filter(|c| c.ty.starts_with("vector"))
            .map(|c| c.name.clone())
            .collect::<Vec<_>>()
    };
    let field = body
        .field
        .or_else(|| vectors(table).into_iter().next())
        .filter(|f| vectors(table).contains(f))
        .ok_or_else(|| {
            Error::invalid(format!("{} has no vector field by that name.", table.name))
        })?;
    let Some(vector) = body.vector else {
        return Err(Error::invalid(if body.text.is_some() {
            "Turn the text into a vector first, and send that."
        } else {
            "Send a vector."
        }));
    };
    if vector.is_empty() || vector.len() > 16_000 || vector.iter().any(|v| !v.is_finite()) {
        return Err(Error::invalid("That is not a vector."));
    }
    let metric = body.metric.as_deref().unwrap_or("cosine");
    let sign = match metric {
        "cosine" => "<=>",
        "l2" => "<->",
        "ip" => "<#>",
        _ => return Err(Error::invalid("The metric is cosine, l2 or ip.")),
    };
    let mut asking = QueryBuilder::new(&catalog, &ctx);
    let mut wheres = match asking.allowed(table, Operation::List, "t")? {
        Where::All => vec![],
        Where::None => return Err(asking.refused()),
        Where::If(sql) => vec![sql],
    };
    visible_field(table, &field, asking.service)?;
    for one in &ask.filters {
        wheres.push(filter_sql(
            table,
            "t",
            one,
            asking.service,
            &mut asking.params,
        )?);
    }
    let place = asking.params.text(Value::from(vector).to_string());
    let distance = format!("(t.{} {sign} ({place})::vector)", ident(&field));
    wheres.push(format!("t.{} IS NOT NULL", ident(&field)));
    if let Some(most) = body.max_distance {
        let place = asking.params.text(most.to_string());
        wheres.push(format!("{distance} <= ({place})::float8"));
    }
    let shown: Vec<String> = table
        .columns
        .iter()
        .filter(|c| Kind::of(&c.ty) != Kind::Other || !c.ty.starts_with("vector"))
        .filter(|c| asking.service || !table.settings.hidden.contains(&c.name))
        .map(|c| c.name.clone())
        .collect();
    let fields: Vec<String> = shown
        .iter()
        .map(|f| format!("t.{}", ident(f)))
        .chain([format!("{distance} AS distance")])
        .collect();
    let sql = format!(
        "SELECT coalesce(json_agg(row_to_json(r)), '[]'::json)::text, \
         count(*) FROM (SELECT {} FROM public.{} t{} ORDER BY {distance} \
         LIMIT {}) r",
        fields.join(", "),
        ident(&table.name),
        where_clause(&wheres),
        body.limit.unwrap_or(10).clamp(1, 200)
    );
    let client = app.db().await?;
    let row = query_one_row(&client, &sql, &asking).await?;
    Ok(json_response(
        StatusCode::OK,
        format!(
            "{{\"data\":{},\"metric\":\"{metric}\",\"count\":{}}}",
            row.get::<_, String>(0),
            row.get::<_, i64>(1)
        ),
    ))
}
