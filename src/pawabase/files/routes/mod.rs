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

/// Every address under `/storage/v1`.
pub fn router() -> Routes {
    whole_files().and(small())
}

/// Files themselves, coming and going.
///
/// They have no limit here. Each bucket sets its largest file, and the bytes go to disk as they
/// come, so nothing of a file is held in memory.
fn whole_files() -> Routes {
    routes![
        // links that carry their own permission: no key needed to use one
        links::open,
        links::send,
        // files, for apps and the people who use them; the bucket's policies decide
        objects::read,
        objects::save,
        objects::save_form,
        objects::remove,
    ]
    .max_body(usize::MAX)
}

fn small() -> Routes {
    routes![
        links::sign,
        links::complete,
        shares::open,
        listings::visible,
        objects::read_transformed,
        listings::list,
        transfers::rename,
        transfers::copy,
        // buckets and their contents, for Studio and secret keys only
        manage::buckets::list,
        manage::buckets::create,
        manage::buckets::show,
        manage::buckets::change,
        manage::buckets::remove,
        manage::objects::list,
        shares::list,
        shares::create,
        shares::revoke,
        manage::stats::show,
    ]
}
