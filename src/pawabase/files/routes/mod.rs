//! Every address of the storage service, in one table.
//!
//! Handlers read the request, ask the modules beside this one, and shape the answer. What a
//! caller may do is decided in [`crate::files::buckets::access`].

pub mod links;
pub mod listings;
pub mod manage;
pub mod objects;
pub mod shares;
pub mod transfers;

use ax1s_http::{Routes, routes};
use std::sync::Arc;

use crate::engine::App;

use crate::files::state::Files;

/// Builds the router for `/storage/v1`.
///
/// Uploads have no body limit of their own here. Each bucket sets its largest file, and the
/// bytes go to disk as they come, so nothing of a file is held in memory.
pub fn router(files: Arc<Files>) -> Routes {
    routes![
        // links that carry their own permission: no key needed to use one
        links::open, // LIMIT DefaultBodyLimit::disable()
        links::put, // LIMIT DefaultBodyLimit::disable()
        links::sign,
        links::complete,
        shares::open,
        // files, for apps and the people who use them; the bucket's policies decide
        listings::visible,
        objects::read, // LIMIT DefaultBodyLimit::disable()
        objects::put, // LIMIT DefaultBodyLimit::disable()
        objects::put, // LIMIT DefaultBodyLimit::disable()
        objects::delete, // LIMIT DefaultBodyLimit::disable()
        objects::read_transformed,
        listings::list,
        transfers::rename,
        transfers::copy,
        // buckets and their contents, for Studio and secret keys only
        manage::buckets::list,
        manage::buckets::create,
        manage::buckets::show,
        manage::buckets::change,
        manage::buckets::delete,
        manage::objects::list,
        shares::list,
        shares::create,
        shares::revoke,
        manage::stats::show,
    ]
}
