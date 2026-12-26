//! `/functions/v1/manage`: Studio's side of functions.

pub mod functions;
pub mod runs;
pub mod triggers;
pub mod values;

use std::sync::Arc;
use axum::{Router, routing::{delete, get, patch, post}};
use kernel::App;
use crate::webhooks::{incoming, outgoing};

pub fn router() -> Router<Arc<App>> {
    Router::new()
        .route("/functions/v1/manage/functions", get(functions::list).post(functions::create))
        .route("/functions/v1/manage/functions/check", post(functions::check))
        .route("/functions/v1/manage/functions/{name}", get(functions::one).patch(functions::change).delete(functions::remove))
        .route("/functions/v1/manage/functions/{name}/versions", get(functions::versions))
        .route("/functions/v1/manage/functions/{name}/versions/{version}", get(functions::version))
        .route("/functions/v1/manage/functions/{name}/versions/{version}/restore", post(functions::restore))
        .route("/functions/v1/manage/functions/{name}/try", post(functions::attempt))
        .route("/functions/v1/manage/functions/{name}/triggers", get(triggers::list).post(triggers::create))
        .route("/functions/v1/manage/functions/{name}/triggers/{id}", patch(triggers::change).delete(triggers::remove))
        .route("/functions/v1/manage/functions/{name}/triggers/{id}/run", post(triggers::run))
        .route("/functions/v1/manage/schedules", get(triggers::schedules))
        .route("/functions/v1/manage/values", get(values::list).put(values::set).delete(values::remove_asked))
        .route("/functions/v1/manage/values/{name}", delete(values::remove))
        .route("/functions/v1/manage/runs", get(runs::list))
        .route("/functions/v1/manage/runs/replay-failed", post(runs::replay_failed))
        .route("/functions/v1/manage/runs/{id}", get(runs::one))
        .route("/functions/v1/manage/runs/{id}/replay", post(runs::replay))
        .route("/functions/v1/manage/runs/{id}/cancel", post(runs::cancel))
        .route("/functions/v1/manage/stats", get(runs::stats))
        .route("/webhooks/v1/manage/outgoing", get(outgoing::list).post(outgoing::create))
        .route("/webhooks/v1/manage/outgoing/{id}", get(outgoing::get).patch(outgoing::change).delete(outgoing::remove))
        .route("/webhooks/v1/manage/outgoing/{id}/test", post(outgoing::test))
        .route("/webhooks/v1/manage/outgoing/{id}/rotate", post(outgoing::rotate))
        .route("/webhooks/v1/manage/deliveries", get(outgoing::deliveries))
        .route("/webhooks/v1/manage/deliveries/{id}", get(outgoing::delivery))
        .route("/webhooks/v1/manage/deliveries/{id}/replay", post(outgoing::replay))
        .route("/webhooks/v1/manage/incoming", get(incoming::list).post(incoming::create))
        .route("/webhooks/v1/manage/incoming/{name}", get(incoming::get).patch(incoming::change).delete(incoming::remove))
        .route("/webhooks/v1/manage/received", get(incoming::received))
        .route("/webhooks/v1/manage/received/{id}", get(incoming::message))
        .route("/webhooks/v1/manage/received/{id}/replay", post(incoming::replay))
}
