//! Every address of functions and webhooks, in one table.
//!
//! Handlers read the request, ask the modules beside this one, and shape the answer. Whoever may
//! call a function is decided in [`crate::functions::execution::access`].

pub mod call;
pub mod manage;
pub mod receive;

use ax1s_http::{Routes, routes};
use std::sync::Arc;

use crate::engine::App;

/// What manages functions is sent at most this much: code of 256 KB, written as JSON.
const LARGEST: usize = 8 << 20;

/// Builds the router for `/functions/v1` and `/webhooks/v1`.
pub fn router() -> Routes {
    routes![
        // calling a function, with whatever comes after its name
        call::bare,
        call::deeper,
        // messages from other services
        receive::receive,
        // each has a limit of its own
    ]
}
