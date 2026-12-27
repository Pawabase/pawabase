//! Every address of the realtime service, in one table.
//!
//! Handlers read the request, ask the modules beside this one, and shape the answer. What a
//! caller may do on a channel is decided in [`crate::realtime::channels::authorize`].

pub mod channels;
pub mod manage;
pub mod socket;
pub mod stream;

use ax1s_http::{Routes, routes};
use std::sync::Arc;

use crate::engine::App;

use crate::realtime::state::Realtime;

/// Builds the router: every address, and the handler that answers it.
///
/// The addresses under `manage` ask for [`crate::engine::Admin`] in their handlers, so a publishable key
/// or a signed-in person is refused there before anything is read.
pub fn router(realtime: Arc<Realtime>) -> Routes {
    routes![
        // the socket: one connection for everything. Studio's page has its own address for it
        socket::open,
        socket::open,
        // the same over plain HTTP, for servers and for browsers that only listen
        stream::listen,
        channels::publish,
        channels::presence,
        channels::history,
        // who is connected now
        manage::connections::connections,
        manage::connections::disconnect,
        // what is said now, channel by channel
        manage::live::channels,
        manage::live::channel,
        manage::live::clear,
        manage::live::remove,
        manage::live::activity,
        // the rules of channels
        manage::rules::list,
        manage::rules::save,
        manage::rules::delete,
        // numbers
        manage::stats::active,
        manage::stats::stats,
    ]
}
