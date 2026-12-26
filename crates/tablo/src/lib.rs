//! The data API. A request becomes one query: Postgres filters, checks the policy and writes the JSON, and this passes it on.

mod ask;
mod batch;
mod docs;
mod manage;
mod read;
mod rows;
mod write;

use std::sync::Arc;
use axum::Router;
use kernel::App;

pub const MIGRATIONS: kernel::db::Migrations = &[("tablo/0001_saved", include_str!("../migrations/0001_saved.sql"))];

pub async fn install(_: &Arc<App>) -> anyhow::Result<Router<Arc<App>>> {
    Ok(Router::new().nest("/rest/v1/manage", manage::routes()).nest("/rest/v1", rows::routes()))
}
