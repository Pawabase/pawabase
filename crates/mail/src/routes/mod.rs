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

use std::sync::Arc;

use axum::{
    Router,
    routing::{get, post},
};
use kernel::App;

/// The address table.
pub fn router() -> Router<Arc<App>> {
    Router::new()
        // for the project's own servers, and for Sendly
        .route("/mail/v1/send", post(messages::send))
        .route("/mail/v1/hooks/sendly", post(hooks::hook))
        .route("/mail/v1/hooks/sendly/own", post(hooks::hook))
        // the provider
        .route("/mail/v1/manage/mail/config", get(provider::config))
        .route(
            "/mail/v1/manage/mail/connection",
            post(provider::connection),
        )
        .route(
            "/mail/v1/manage/mail/provider",
            get(provider::show)
                .put(provider::save)
                .delete(provider::remove),
        )
        // sending from Studio, the log, and what became of it
        .route("/mail/v1/manage/mail/test", post(messages::now))
        .route("/mail/v1/manage/mail/send", post(messages::now))
        .route("/mail/v1/manage/mail/log", get(messages::list))
        .route("/mail/v1/manage/mail/log/{id}", get(messages::one))
        .route("/mail/v1/manage/mail/log/{id}/retry", post(messages::again))
        .route(
            "/mail/v1/manage/mail/log/{id}/cancel",
            post(messages::cancel),
        )
        .route("/mail/v1/manage/mail/insights", get(insights::insights))
        // what templates share, and trying them out
        .route("/mail/v1/manage/mail/render", post(templates::preview))
        .route("/mail/v1/manage/mail/kit", get(kit::kit).put(kit::save_kit))
        .route(
            "/mail/v1/manage/mail/templates/usage",
            get(templates::usage),
        )
        // templates and their versions
        .route(
            "/mail/v1/manage/mail-templates",
            get(templates::list).post(templates::create),
        )
        .route(
            "/mail/v1/manage/mail-templates/{name}",
            get(templates::one)
                .put(templates::replace)
                .delete(templates::remove),
        )
        .route(
            "/mail/v1/manage/mail-templates/{name}/publish",
            post(templates::publish),
        )
        .route(
            "/mail/v1/manage/mail-templates/{name}/rename",
            post(templates::rename),
        )
        .route(
            "/mail/v1/manage/mail-templates/{name}/versions",
            get(versions::versions),
        )
        .route(
            "/mail/v1/manage/mail-templates/{name}/versions/{number}",
            get(versions::version),
        )
        .route(
            "/mail/v1/manage/mail-templates/{name}/versions/{number}/restore",
            post(versions::restore),
        )
}
