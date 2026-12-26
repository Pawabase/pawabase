//! Every address of the data API, in one table.
//!
//! Handlers read the request, let the modules beside this one put the SQL together, run it, and
//! shape the answer.

pub mod batch;
pub mod manage;
pub mod rows;
pub mod similar;

use std::sync::Arc;

use axum::{
    Router,
    routing::{get, post},
};
use kernel::App;

/// Builds the router.
///
/// The two halves are nested apart, so that a table can never answer for an address under
/// `manage`. That is also why no table may be called `manage` or `batch`.
pub fn router() -> Router<Arc<App>> {
    Router::new()
        .nest("/rest/v1/manage", manage::routes())
        .nest("/rest/v1", data())
}

/// The rows of tables, for apps and the people who use them. Each table's policies decide.
fn data() -> Router<Arc<App>> {
    Router::new()
        // several changes at once
        .route("/batch", post(batch::run))
        // the rows of one table
        .route("/{table}", get(rows::list).post(rows::create))
        .route("/{table}/similar", post(similar::similar))
        // one row
        .route(
            "/{table}/{id}",
            get(rows::one)
                .patch(rows::change)
                .put(rows::replace)
                .delete(rows::remove),
        )
}
