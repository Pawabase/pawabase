//! What Studio and code with a secret key change about the data itself.

pub mod columns;
pub mod docs;
pub mod indexes;
pub mod policies;
pub mod saved_queries;
pub mod sql;
pub mod tables;
pub mod try_policy;

use ax1s_http::{Routes, routes};
use std::sync::Arc;

use crate::engine::App;

/// What Studio and secret keys manage. Every handler asks for [`crate::engine::Admin`].
pub fn routes() -> Routes {
    routes![
        // tables, and their settings
        tables::list,
        tables::create,
        tables::one,
        tables::change,
        tables::remove,
        // the fields of a table
        columns::add,
        columns::change,
        columns::remove,
        // its indexes
        indexes::list,
        indexes::add,
        indexes::remove,
        // policies with a name of their own
        policies::list,
        policies::create,
        try_policy::attempt,
        policies::change,
        policies::remove,
        // SQL someone wrote, and what they saved of it
        sql::run,
        saved_queries::saved,
        saved_queries::save,
        saved_queries::forget,
        // what the API looks like, for tools
        docs::describe,
        docs::types,
    ]
}
