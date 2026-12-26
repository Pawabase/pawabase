//! Every address of the realtime service, in one table.
//!
//! Handlers read the request, ask the modules beside this one, and shape the answer. What a
//! caller may do on a channel is decided in [`crate::channels::authorize`].

pub mod channels;
pub mod manage;
pub mod socket;
pub mod stream;

use std::sync::Arc;

use axum::{
    Router,
    routing::{delete, get, post, put},
};
use kernel::App;

use crate::state::Realtime;

/// Builds the router: every address, and the handler that answers it.
///
/// The addresses under `manage` ask for [`kernel::Admin`] in their handlers, so a publishable key
/// or a signed-in person is refused there before anything is read.
pub fn router(realtime: Arc<Realtime>) -> Router<Arc<App>> {
    Router::new()
        // the socket: one connection for everything. Studio's page has its own address for it
        .route("/realtime/v1/socket", get(socket::open))
        .route("/studio/ws/realtime", get(socket::open))
        // the same over plain HTTP, for servers and for browsers that only listen
        .route("/realtime/v1/sse", get(stream::listen))
        .route("/realtime/v1/publish", post(channels::publish))
        .route(
            "/realtime/v1/channels/{channel}/presence",
            get(channels::presence),
        )
        .route(
            "/realtime/v1/channels/{channel}/history",
            get(channels::history),
        )
        // who is connected now
        .route(
            "/realtime/v1/manage/connections",
            get(manage::connections::connections),
        )
        .route(
            "/realtime/v1/manage/connections/{id}",
            delete(manage::connections::disconnect),
        )
        // what is said now, channel by channel
        .route("/realtime/v1/manage/live", get(manage::live::channels))
        .route(
            "/realtime/v1/manage/live/{channel}",
            get(manage::live::channel),
        )
        .route(
            "/realtime/v1/manage/live/{channel}/subscribers",
            delete(manage::live::clear),
        )
        .route(
            "/realtime/v1/manage/live/{channel}/subscribers/{id}",
            delete(manage::live::remove),
        )
        .route("/realtime/v1/manage/activity", get(manage::live::activity))
        // the rules of channels
        .route("/realtime/v1/manage/channels", get(manage::rules::list))
        .route(
            "/realtime/v1/manage/channels/{pattern}",
            put(manage::rules::save).delete(manage::rules::delete),
        )
        // numbers
        .route("/realtime/v1/manage/active", get(manage::stats::active))
        .route("/realtime/v1/manage/stats", get(manage::stats::stats))
        .with_state(realtime)
}
