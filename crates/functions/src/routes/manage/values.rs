//! What functions find in `env`. Only names come back.

use std::collections::BTreeMap;
use std::sync::Arc;

use axum::Json;
use axum::extract::{Path, Query, State};
use axum::http::StatusCode;
use kernel::app::audit;
use kernel::{Admin, App, Error, Result};
use serde::Deserialize;
use serde_json::{Value, json};

use crate::names;
use crate::state::{ENV, of};
use crate::store::page::{Filters, Page};

/// The largest single value.
const LARGEST: usize = 32 << 10;

/// Every call is sent all of them.
const MOST: usize = 256 << 10;

/// What a list can be narrowed to.
#[derive(Deserialize)]
pub struct Asked {
    pub q: Option<String>,
}
/// The value a `DELETE` with a query is about.
#[derive(Deserialize)]
pub struct Named {
    pub name: String,
}
/// `GET …/values`: their names and when each was set.
pub async fn list(
    State(app): State<Arc<App>>,
    _: Admin,
    Query(page): Query<Page>,
    Query(asked): Query<Asked>,
) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("position(lower($) IN lower(e.name)) > 0", asked.q);
    Ok(Json(
        page.of(
            &app.db().await?,
            "SELECT e.name, jsonb_build_object('name', e.name, \
             'updated_at', e.updated_at) AS row FROM fn.env e WHERE {}",
            "name",
            &filters,
        )
        .await?,
    ))
}

/// `{"STRIPE_KEY": "sk_…"}`: these are set, the others stay.
pub async fn set(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Json(values): Json<BTreeMap<String, String>>,
) -> Result<StatusCode> {
    if values.is_empty() {
        return Err(Error::invalid(
            "Send the values to set: {\"NAME\": \"value\"}.",
        ));
    }
    for (name, value) in &values {
        names::value(name)?;
        if value.len() > LARGEST {
            return Err(
                Error::invalid(format!("{name} is longer than {} KB.", LARGEST >> 10))
                    .code("too_large"),
            );
        }
    }
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    for (name, value) in &values {
        tx.execute(
            "INSERT INTO fn.env (name, sealed) VALUES ($1, $2) ON \
             CONFLICT (name) DO UPDATE SET sealed = excluded.sealed, updated_at = now()",
            &[
                name,
                &app.seal.seal(&format!("value {name}"), value.as_bytes()),
            ],
        )
        .await?;
    }
    if tx
        .query_one(
            "SELECT coalesce(sum(length(sealed)), 0)::bigint FROM fn.env",
            &[],
        )
        .await?
        .get::<_, i64>(0)
        > MOST as i64
    {
        return Err(Error::invalid(format!(
            "Together the values are larger than {} KB.",
            MOST >> 10
        ))
        .code("too_large"));
    }
    audit(
        &tx,
        &ctx,
        "values.set",
        &values.keys().cloned().collect::<Vec<_>>().join(", "),
        json!({}),
    )
    .await?;
    tx.commit().await?;
    of(&app)?.changed(&app, ENV).await?;
    Ok(StatusCode::NO_CONTENT)
}

/// `DELETE …/values?name=…`: the same as with the name in the path.
pub async fn remove_asked(
    state: State<Arc<App>>,
    ctx: Admin,
    Query(Named { name }): Query<Named>,
) -> Result<StatusCode> {
    remove(state, ctx, Path(name)).await
}
/// `DELETE …/values/{name}`.
pub async fn remove(
    State(app): State<Arc<App>>,
    ctx: Admin,
    Path(name): Path<String>,
) -> Result<StatusCode> {
    let client = app.db().await?;
    if client
        .execute("DELETE FROM fn.env WHERE name = $1", &[&name])
        .await?
        == 0
    {
        return Err(Error::not_found("There is no such value."));
    }
    audit(&client, &ctx, "values.deleted", &name, json!({})).await?;
    of(&app)?.changed(&app, ENV).await?;
    Ok(StatusCode::NO_CONTENT)
}
