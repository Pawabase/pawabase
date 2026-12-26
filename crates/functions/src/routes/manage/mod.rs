//! Studio's side of functions and webhooks: `/functions/v1/manage` and `/webhooks/v1/manage`.
//!
//! Every handler below takes [`kernel::Admin`], so a publishable key or a signed-in person never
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

use std::sync::Arc;

use axum::Router;
use axum::routing::{delete, get, patch, post};
use kernel::App;

/// Builds the router of everything Studio manages here.
pub fn router() -> Router<Arc<App>> {
    Router::new()
        // functions and their code
        .route(
            "/functions/v1/manage/functions",
            get(functions::list).post(functions::create),
        )
        .route("/functions/v1/manage/functions/check", post(trying::check))
        .route(
            "/functions/v1/manage/functions/{name}",
            get(functions::one)
                .patch(functions::change)
                .delete(functions::remove),
        )
        .route(
            "/functions/v1/manage/functions/{name}/try",
            post(trying::attempt),
        )
        .route(
            "/functions/v1/manage/functions/{name}/versions",
            get(versions::versions),
        )
        .route(
            "/functions/v1/manage/functions/{name}/versions/{version}",
            get(versions::version),
        )
        .route(
            "/functions/v1/manage/functions/{name}/versions/{version}/restore",
            post(versions::restore),
        )
        // what starts them: events and schedules
        .route(
            "/functions/v1/manage/functions/{name}/triggers",
            get(triggers::list).post(triggers::create),
        )
        .route(
            "/functions/v1/manage/functions/{name}/triggers/{id}",
            patch(triggers::change).delete(triggers::remove),
        )
        .route(
            "/functions/v1/manage/functions/{name}/triggers/{id}/run",
            post(triggers::run),
        )
        .route("/functions/v1/manage/schedules", get(triggers::schedules))
        // the values they find in `env`
        .route(
            "/functions/v1/manage/values",
            get(values::list)
                .put(values::set)
                .delete(values::remove_asked),
        )
        .route("/functions/v1/manage/values/{name}", delete(values::remove))
        // what ran
        .route("/functions/v1/manage/runs", get(runs::list))
        .route(
            "/functions/v1/manage/runs/replay-failed",
            post(runs::replay_failed),
        )
        .route("/functions/v1/manage/runs/{id}", get(runs::one))
        .route("/functions/v1/manage/runs/{id}/replay", post(runs::replay))
        .route("/functions/v1/manage/runs/{id}/cancel", post(runs::cancel))
        .route("/functions/v1/manage/stats", get(runs::stats))
        // webhooks we send, and every delivery of them
        .route(
            "/webhooks/v1/manage/outgoing",
            get(outgoing::list).post(outgoing::create),
        )
        .route(
            "/webhooks/v1/manage/outgoing/{id}",
            get(outgoing::get)
                .patch(outgoing::change)
                .delete(outgoing::remove),
        )
        .route(
            "/webhooks/v1/manage/outgoing/{id}/test",
            post(outgoing::test),
        )
        .route(
            "/webhooks/v1/manage/outgoing/{id}/rotate",
            post(outgoing::rotate),
        )
        .route("/webhooks/v1/manage/deliveries", get(deliveries::list))
        .route("/webhooks/v1/manage/deliveries/{id}", get(deliveries::one))
        .route(
            "/webhooks/v1/manage/deliveries/{id}/replay",
            post(deliveries::replay),
        )
        // webhooks we take, and every message that came
        .route(
            "/webhooks/v1/manage/incoming",
            get(incoming::list).post(incoming::create),
        )
        .route(
            "/webhooks/v1/manage/incoming/{name}",
            get(incoming::get)
                .patch(incoming::change)
                .delete(incoming::remove),
        )
        .route("/webhooks/v1/manage/received", get(received::list))
        .route("/webhooks/v1/manage/received/{id}", get(received::one))
        .route(
            "/webhooks/v1/manage/received/{id}/replay",
            post(received::replay),
        )
}
