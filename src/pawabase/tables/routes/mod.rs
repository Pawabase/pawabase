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

/// Builds the router.
///
/// The two halves are nested apart, so that a table can never answer for an address under
/// `manage`. That is also why no table may be called `manage` or `batch`.
pub fn router() -> Routes {
    routes![
    ]
}

/// The rows of tables, for apps and the people who use them. Each table's policies decide.
fn data() -> Routes {
    routes![
        // several changes at once
        batch::run,
        // the rows of one table
        rows::list,
        rows::create,
        similar::similar,
        // one row
        rows::one,
        rows::change,
        rows::replace,
        rows::remove,
    ]
}
