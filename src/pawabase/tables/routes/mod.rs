//! Every address of the data API, in one table.
//!
//! Handlers read the request, let the modules beside this one put the SQL together, run it, and
//! shape the answer.

pub mod batch;
pub mod manage;
pub mod rows;
pub mod similar;

use ax1s_http::{Routes, routes};
use std::sync::Arc;

use crate::engine::App;

/// Every address: `manage` first, then the tables.
///
/// An address under `manage` is found before a table of that name would be. That is why no table
/// may be called `manage` or `batch`.
pub fn router() -> Routes {
    Routes::new().at("/rest/v1/manage", manage::routes()).at("/rest/v1", data())
}

/// The rows of tables, for apps and the people who use them. Each table's policies decide.
fn data() -> Routes {
    routes![
        // several changes at once
        batch::run,
        // the rows of one table
        rows::list_rows,
        rows::create_rows,
        similar::similar,
        // one row
        rows::read_row,
        rows::change,
        rows::replace,
        rows::remove,
    ]
}
