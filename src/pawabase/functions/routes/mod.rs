//! Every address of functions and webhooks, in one table.
//!
//! Handlers read the request, ask the modules beside this one, and shape the answer. Whoever may
//! call a function is decided in [`crate::functions::execution::access`].

pub mod call;
pub mod manage;
pub mod receive;

use std::sync::Arc;

use crate::engine::App;
use axum::Router;
use axum::extract::DefaultBodyLimit;
use axum::routing::{any, post};

/// What manages functions is sent at most this much: code of 256 KB, written as JSON.
const LARGEST: usize = 8 << 20;

/// Builds the router for `/functions/v1` and `/webhooks/v1`.
pub fn router() -> Router<Arc<App>> {
    let open = Router::new()
        // calling a function, with whatever comes after its name
        .route("/functions/v1/{name}", any(call::bare))
        .route("/functions/v1/{name}/{*rest}", any(call::deeper))
        // messages from other services
        .route("/webhooks/v1/{name}", post(receive::receive))
        .layer(DefaultBodyLimit::disable()); // each has a limit of its own
    manage::router().layer(DefaultBodyLimit::max(LARGEST)).merge(open)
}
