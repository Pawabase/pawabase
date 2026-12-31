//! `/control/v1`: the project itself. Its keys, settings, request log and what happened in it.
//!
//! Every address needs a secret key or someone signed in to Studio, except the two that say
//! whether the server is up. The SQL is in [`crate::control::store`].

mod audit;
mod events;
mod keys;
mod logs;
mod overview;
mod plan;
mod query;
mod settings;
mod status;
mod status_page;

use ax1s_http::{Routes, routes};
use std::sync::Arc;

use crate::engine::{App, db::Migrations};

/// The tables of this crate: the request log, its counts, and what was measured.
pub const MIGRATIONS: Migrations = &[
    ("control/0001_control", include_str!("../migrations/0001_control.sql")),
    ("control/0002_numbers", include_str!("../migrations/0002_numbers.sql")),
    ("control/0003_usage", include_str!("../migrations/0003_usage.sql")),
];

/// The version of this program, as `status` and `overview` say it.
const VERSION: &str = env!("CARGO_PKG_VERSION");

pub fn routes() -> Routes {
    routes![
        // Is it up? `healthz` only says the program answers; `status` asks the database too.
        status::healthz,
        status::health,
        status::project,
        status::auth,
        status::storage,
        status::realtime,
        status::mail,
        status::status,
        // What the project's own users may see of how it is doing.
        status_page::show,
        status_page::data,
        // The project at a glance.
        overview::overview,
        // What was asked, and what happened.
        logs::list,
        audit::list,
        events::list,
        // API keys.
        keys::list,
        keys::create,
        keys::revoke,
        // The project's name and the websites that may call it.
        settings::show,
        settings::change,
        // What Pawabase Cloud asks and tells.
        plan::show,
        plan::change,
    ]
}
