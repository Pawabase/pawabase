//! The addresses Studio asks, and nothing else: each group's handlers are in a file of their own.
//!
//! All but `/config.json`, `/session` and Studio's own sign-in ask for an admin (`kernel::Admin`) in the handler's arguments, before any of its code runs.

use std::sync::Arc;

use axum::Router;
use axum::extract::DefaultBodyLimit;
use axum::routing::{any, get, post, put};
use kernel::App;

mod api;
mod audit;
mod batch;
mod logs;
mod objects;
mod session;

/// The whole address table of this part.
pub fn routes() -> Router<Arc<App>> {
    Router::new()
        // before and around signing in
        .route("/config.json", get(session::config))
        .route("/session", post(session::sign_in))
        .route("/studio/session", get(session::session_route))
        .route("/studio/realtime/ticket", get(session::ticket))
        // files go straight through: what a bucket takes is checked by the storage part, not by a limit here
        .route(
            "/studio/api/object/{bucket}/{*key}",
            get(objects::show)
                .put(objects::put)
                .layer(DefaultBodyLimit::disable()),
        )
        .route(
            "/studio/api/avatar/{user}",
            put(objects::avatar).layer(DefaultBodyLimit::max(10 << 20)),
        )
        // answers that are not JSON
        .route("/studio/api/platform/audit/export", get(audit::audit_sheet))
        // everything else the pages ask, one at a time or many in one request
        .route("/studio/api/batch", post(batch::batch))
        .route("/studio/api/{service}/{*path}", any(api::call))
        // Traffic, Logs and Analytics
        .route("/logs/v1/{*path}", get(logs::log).patch(logs::log_change))
}
