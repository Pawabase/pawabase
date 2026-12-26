//! Every address of the storage service, in one table.
//!
//! Handlers read the request, ask the modules beside this one, and shape the answer. What a
//! caller may do is decided in [`crate::buckets::access`].

pub mod links;
pub mod listings;
pub mod manage;
pub mod objects;
pub mod shares;
pub mod transfers;

use std::sync::Arc;

use axum::{
    Router,
    extract::DefaultBodyLimit,
    routing::{delete, get, post},
};
use kernel::App;

use crate::state::Files;

/// Builds the router for `/storage/v1`.
///
/// Uploads have no body limit of their own here. Each bucket sets its largest file, and the
/// bytes go to disk as they come, so nothing of a file is held in memory.
pub fn router(files: Arc<Files>) -> Router<Arc<App>> {
    let object = get(objects::read)
        .put(objects::put)
        .post(objects::put)
        .delete(objects::delete)
        .layer(DefaultBodyLimit::disable());
    let signed = get(links::open)
        .put(links::put)
        .layer(DefaultBodyLimit::disable());

    Router::new()
        // links that carry their own permission: no key needed to use one
        .route("/storage/v1/signed/{bucket}/{*key}", signed)
        .route("/storage/v1/sign/{bucket}/{*key}", post(links::sign))
        .route(
            "/storage/v1/complete/{bucket}/{*key}",
            post(links::complete),
        )
        .route("/storage/v1/share/{token}", get(shares::open))
        // files, for apps and the people who use them; the bucket's policies decide
        .route("/storage/v1/buckets", get(listings::visible))
        .route("/storage/v1/object/{bucket}/{*key}", object)
        .route(
            "/storage/v1/files/{bucket}/{*key}",
            get(objects::read_transformed),
        )
        .route("/storage/v1/list/{bucket}", get(listings::list))
        .route("/storage/v1/move/{bucket}/{*key}", post(transfers::rename))
        .route("/storage/v1/copy/{bucket}/{*key}", post(transfers::copy))
        // buckets and their contents, for Studio and secret keys only
        .route(
            "/storage/v1/manage/buckets",
            get(manage::buckets::list).post(manage::buckets::create),
        )
        .route(
            "/storage/v1/manage/buckets/{bucket}",
            get(manage::buckets::show)
                .patch(manage::buckets::change)
                .delete(manage::buckets::delete),
        )
        .route(
            "/storage/v1/manage/buckets/{bucket}/objects",
            get(manage::objects::list),
        )
        .route(
            "/storage/v1/manage/buckets/{bucket}/shares",
            get(shares::list).post(shares::create),
        )
        .route(
            "/storage/v1/manage/buckets/{bucket}/shares/{id}",
            delete(shares::revoke),
        )
        .route("/storage/v1/manage/stats", get(manage::stats::show))
        .with_state(files)
}
