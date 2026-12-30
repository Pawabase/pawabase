//! The data API: `/rest/v1`. A request becomes one query. Postgres filters, checks the policy
//! and writes the JSON, and this passes it on.
//!
//! # How it is laid out
//!
//! | Module | What it holds |
//! |---|---|
//! | `routes` | the address table, and one file of handlers for each resource |
//! | `query` | reading: what an address asks for, and the SQL it becomes |
//! | `write` | making, changing and deleting rows, each as one statement |
//! | `schema` | the shape of tables: names, types, fields, and settings |
//! | `policies` | policies with a name of their own, and who uses them |
//! | `docs` | the API as OpenAPI, and as TypeScript |
//! | `store` | running a query, and answering with JSON |
//!
//! # Why one query
//!
//! The policy is part of the SQL, so no row that a caller may not have ever leaves the database.
//! Nothing here fetches rows and filters them afterwards.
//!
//! Values never become part of the SQL text. Names do, always through [`crate::engine::policy::ident`]
//! and only after they were found in the catalog.

// this folder is a crate of its own; inside it, `crate::tables` still means here
use crate as tables;
use pawabase_engine as engine;

mod docs;
mod policies;
mod query;
mod routes;
mod schema;
mod store;
mod write;

use ax1s_http::{Options, options};
use std::sync::Arc;

use crate::engine::{App, db::Migrations};

/// The schema `tablo`. The names are what the database remembers, so neither they nor what they
/// run may change once released.
pub const MIGRATIONS: Migrations =
    &[("tablo/0001_saved", include_str!("migrations/0001_saved.sql"))];

/// Gives back the addresses of the data API. It needs nothing at the start: the tables are read
/// from the project's catalog at each request.
pub async fn install(_: &Arc<App>) -> anyhow::Result<Options> {
    Ok(options! { routes: [routes::router()] })
}
