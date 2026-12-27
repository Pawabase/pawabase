//! Studio's side of functions and webhooks: `/functions/v1/manage` and `/webhooks/v1/manage`.
//!
//! Every handler below takes [`crate::engine::Admin`], so a publishable key or a signed-in person never
//! gets this far.

pub mod deliveries;
pub mod functions;
pub mod incoming;
pub mod outgoing;
pub mod received;
pub mod runs;
pub mod triggers;
pub mod trying;
pub mod values;
pub mod versions;

use ax1s_http::{Routes, routes};
use std::sync::Arc;

use crate::engine::App;

/// Builds the router of everything Studio manages here.
pub fn router() -> Routes {
    routes![
        // functions and their code
        functions::list,
        functions::create,
        trying::check,
        functions::one,
        functions::change,
        functions::remove,
        trying::attempt,
        versions::versions,
        versions::version,
        versions::restore,
        // what starts them: events and schedules
        triggers::list,
        triggers::create,
        triggers::change,
        triggers::remove,
        triggers::run,
        triggers::schedules,
        // the values they find in `env`
        values::list,
        values::set,
        values::remove_asked,
        values::remove,
        // what ran
        runs::list,
        runs::replay_failed,
        runs::one,
        runs::replay,
        runs::cancel,
        runs::stats,
        // webhooks we send, and every delivery of them
        outgoing::list,
        outgoing::create,
        outgoing::show,
        outgoing::change,
        outgoing::remove,
        outgoing::test,
        outgoing::rotate,
        deliveries::list,
        deliveries::one,
        deliveries::replay,
        // webhooks we take, and every message that came
        incoming::list,
        incoming::create,
        incoming::show,
        incoming::change,
        incoming::remove,
        received::list,
        received::one,
        received::replay,
    ]
}
