//! The addresses Studio asks, and nothing else: each group's handlers are in a file of their own.
//!
//! All but `/config.json`, `/session` and Studio's own sign-in ask for an admin (`crate::engine::Admin`) in the handler's arguments, before any of its code runs.

use ax1s_http::{Routes, routes};
use std::sync::Arc;

use crate::engine::App;

mod api;
mod audit;
mod batch;
mod logs;
mod objects;
mod session;

/// The whole address table of this part.
pub fn routes() -> Routes {
    routes![
        // before and around signing in
        session::config,
        session::sign_in,
        session::session_route,
        session::ticket,
        // files go straight through: what a bucket takes is checked by the storage part, not by a limit here
        objects::show, // LIMIT DefaultBodyLimit::disable()
        objects::put, // LIMIT DefaultBodyLimit::disable()
        objects::avatar,
        // answers that are not JSON
        audit::audit_sheet,
        // everything else the pages ask, one at a time or many in one request
        batch::batch,
        api::call,
        // Traffic, Logs and Analytics
        logs::log,
        logs::log_change,
    ]
}
