//! `/control/v1`: the project itself. Its keys, settings, request log and what happened in it.
//!
//! Every address needs a secret key or someone signed in to Studio, except the two that say
//! whether the server is up. The SQL is in [`crate::store`].

mod audit;
mod events;
mod keys;
mod logs;
mod overview;
mod query;
mod settings;
mod status;

use std::sync::Arc;

use axum::{
    Router,
    routing::{delete, get},
};
use kernel::{App, db::Migrations};

/// The tables of this crate: the request log, its counts, and what was measured.
pub const MIGRATIONS: Migrations = &[
    (
        "control/0001_control",
        include_str!("../../migrations/0001_control.sql"),
    ),
    (
        "control/0002_numbers",
        include_str!("../../migrations/0002_numbers.sql"),
    ),
];

/// The version of this program, as `status` and `overview` say it.
const VERSION: &str = env!("CARGO_PKG_VERSION");

pub fn routes() -> Router<Arc<App>> {
    Router::new()
        // Is it up? `healthz` only says the program answers; `status` asks the database too.
        .route("/healthz", get(status::healthz))
        .route("/control/v1/status", get(status::status))
        // The project at a glance.
        .route("/control/v1/overview", get(overview::overview))
        // What was asked, and what happened.
        .route("/control/v1/logs", get(logs::list))
        .route("/control/v1/audit", get(audit::list))
        .route("/control/v1/events", get(events::list))
        // API keys.
        .route("/control/v1/keys", get(keys::list).post(keys::create))
        .route("/control/v1/keys/{id}", delete(keys::revoke))
        // The project's name and the websites that may call it.
        .route(
            "/control/v1/settings",
            get(settings::show).patch(settings::change),
        )
}
