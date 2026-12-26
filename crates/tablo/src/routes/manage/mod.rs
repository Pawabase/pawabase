//! What Studio and code with a secret key change about the data itself.

pub mod columns;
pub mod docs;
pub mod indexes;
pub mod policies;
pub mod saved_queries;
pub mod sql;
pub mod tables;
pub mod try_policy;

use std::sync::Arc;

use axum::{
    Router,
    routing::{delete, get, patch, post},
};
use kernel::App;

/// What Studio and secret keys manage. Every handler asks for [`kernel::Admin`].
pub fn routes() -> Router<Arc<App>> {
    Router::new()
        // tables, and their settings
        .route("/tables", get(tables::list).post(tables::create))
        .route(
            "/tables/{table}",
            get(tables::one)
                .patch(tables::change)
                .delete(tables::remove),
        )
        // the fields of a table
        .route("/tables/{table}/columns", post(columns::add))
        .route(
            "/tables/{table}/columns/{column}",
            patch(columns::change).delete(columns::remove),
        )
        // its indexes
        .route(
            "/tables/{table}/indexes",
            get(indexes::list).post(indexes::add),
        )
        .route("/tables/{table}/indexes/{index}", delete(indexes::remove))
        // policies with a name of their own
        .route("/policies", get(policies::list).post(policies::create))
        .route("/policies/try", post(try_policy::attempt))
        .route(
            "/policies/{name}",
            patch(policies::change).delete(policies::remove),
        )
        // SQL someone wrote, and what they saved of it
        .route("/sql", post(sql::run))
        .route(
            "/sql/saved",
            get(saved_queries::saved).post(saved_queries::save),
        )
        .route("/sql/saved/{id}", delete(saved_queries::forget))
        // what the API looks like, for tools
        .route("/openapi", get(docs::openapi))
        .route("/types", get(docs::types))
}
