//! What functions find in `env`. Only names come back.

use std::{collections::BTreeMap, sync::Arc};
use axum::{Json, extract::{Path, Query, State}, http::StatusCode};
use kernel::{Admin, App, Error, Result, app::audit};
use serde::Deserialize;
use serde_json::{Value, json};
use crate::{names, page::{Filters, Page}, state::{ENV, of}};

const LARGEST: usize = 32 << 10;
/// Every call is sent all of them.
const MOST: usize = 256 << 10;

#[derive(Deserialize)] pub struct Asked { q: Option<String> }
pub async fn list(State(app): State<Arc<App>>, _: Admin, Query(page): Query<Page>, Query(asked): Query<Asked>) -> Result<Json<Value>> {
    let mut filters = Filters::default();
    filters.add("position(lower($) IN lower(e.name)) > 0", asked.q);
    Ok(Json(page.of(&app.db().await?, "SELECT e.name, jsonb_build_object('name', e.name, 'updated_at', e.updated_at) AS row FROM fn.env e WHERE {}", "name", &filters).await?))
}
/// `{"STRIPE_KEY": "sk_…"}`: these are set, the others stay.
pub async fn set(State(app): State<Arc<App>>, ctx: Admin, Json(values): Json<BTreeMap<String, String>>) -> Result<StatusCode> {
    if values.is_empty() { return Err(Error::invalid("Send the values to set: {\"NAME\": \"value\"}.")); }
    for (name, value) in &values {
        names::value(name)?;
        if value.len() > LARGEST { return Err(Error::invalid(format!("{name} is longer than {} KB.", LARGEST >> 10)).code("too_large")); }
    }
    let mut client = app.db().await?;
    let tx = client.transaction().await?;
    for (name, value) in &values {
        tx.execute("INSERT INTO fn.env (name, sealed) VALUES ($1, $2) ON CONFLICT (name) DO UPDATE SET sealed = excluded.sealed, updated_at = now()", &[name, &app.seal.seal(&format!("value {name}"), value.as_bytes())]).await?;
    }
    if tx.query_one("SELECT coalesce(sum(length(sealed)), 0)::bigint FROM fn.env", &[]).await?.get::<_, i64>(0) > MOST as i64 { return Err(Error::invalid(format!("Together the values are larger than {} KB.", MOST >> 10)).code("too_large")); }
    audit(&tx, &ctx, "values.set", &values.keys().cloned().collect::<Vec<_>>().join(", "), json!({})).await?;
    tx.commit().await?;
    of(&app)?.changed(&app, ENV).await?;
    Ok(StatusCode::NO_CONTENT)
}
#[derive(Deserialize)] pub struct Named { name: String }
pub async fn remove_asked(state: State<Arc<App>>, ctx: Admin, Query(Named { name }): Query<Named>) -> Result<StatusCode> { remove(state, ctx, Path(name)).await }
pub async fn remove(State(app): State<Arc<App>>, ctx: Admin, Path(name): Path<String>) -> Result<StatusCode> {
    let client = app.db().await?;
    if client.execute("DELETE FROM fn.env WHERE name = $1", &[&name]).await? == 0 { return Err(Error::not_found("There is no such value.")); }
    audit(&client, &ctx, "values.deleted", &name, json!({})).await?;
    of(&app)?.changed(&app, ENV).await?;
    Ok(StatusCode::NO_CONTENT)
}
