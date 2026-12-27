//! Every address of the mail part, in one table.
//!
//! Handlers check who asks through their arguments: `Admin` is a secret key or a person in Studio.
//! Only Sendly's events come without a key; they are signed instead.

mod hooks;
mod insights;
mod kit;
mod messages;
mod provider;
mod query;
mod templates;
mod versions;

use ax1s_http::{Routes, routes};
use std::sync::Arc;

use crate::engine::App;

/// The address table.
pub fn router() -> Routes {
    routes![
        // for the project's own servers, and for Sendly
        messages::send,
        hooks::hook,
        hooks::own_hook,
        // the provider
        provider::config,
        provider::connection,
        provider::show,
        provider::save,
        provider::remove,
        // sending from Studio, the log, and what became of it
        messages::now,
        messages::test,
        messages::list,
        messages::one,
        messages::again,
        messages::cancel,
        insights::insights,
        // what templates share, and trying them out
        templates::preview,
        kit::kit,
        kit::save_kit,
        templates::usage,
        // templates and their versions
        templates::list,
        templates::create,
        templates::one,
        templates::replace,
        templates::remove,
        templates::publish,
        templates::rename,
        versions::versions,
        versions::version,
        versions::restore,
    ]
}
