//! `/storage/v1`: buckets of files, kept in a folder or in S3; links to them; pictures in other
//! sizes.
//!
//! # How it is laid out
//!
//! | Module | What it holds |
//! |---|---|
//! | `routes` | the address table, and one file of handlers for each resource |
//! | `buckets` | buckets, their policies, and the copy of them in memory |
//! | `objects` | the rows of files: finding, placing, moving, listing |
//! | `uploads` | a file on its way in, until it has its name |
//! | `delivery` | sending a file safely, whole or in part |
//! | `links` | signed links that work without a key |
//! | `pictures` | pictures in other sizes and formats |
//! | `store` | the bytes, in a folder or in S3 |
//! | `jobs` | clearing away what belongs to no file |
//!
//! Other parts of the server only use what this file exports: [`install`], [`MIGRATIONS`] and
//! [`totals`].

mod buckets;
mod delivery;
mod jobs;
mod links;
mod objects;
mod pictures;
mod routes;
mod state;
mod store;
mod uploads;

use std::sync::{Arc, atomic::AtomicU64};

use arc_swap::ArcSwap;
use axum::Router;
use kernel::{App, Result, db::Migrations};
use tokio::sync::{Notify, Semaphore};

use crate::{
    buckets::cache::Buckets, jobs::sweep::sweep_forever, links::grant::derive_link_key,
    state::Files,
};

pub use crate::state::Limits;

/// The schema `files`, step by step. The names are what the database remembers, so neither they
/// nor what they run may change once released.
pub const MIGRATIONS: Migrations = &[
    (
        "files/0001_files",
        include_str!("../migrations/0001_files.sql"),
    ),
    (
        "files/0002_options",
        include_str!("../migrations/0002_options.sql"),
    ),
];

/// Adds the storage service to a project and gives back its addresses.
pub async fn install(app: &Arc<App>) -> anyhow::Result<Router<Arc<App>>> {
    install_with(app, Limits::default()).await
}

/// The same with limits of one's own. Tests use it to make waiting short.
///
/// Reads every bucket, opens the store and starts the sweeper. Fails when the store cannot be
/// used, so that a wrong S3 key is found at the start and not by the first upload.
pub async fn install_with(app: &Arc<App>, limits: Limits) -> anyhow::Result<Router<Arc<App>>> {
    let tmp = app.settings.data.join("files/tmp");
    tokio::fs::create_dir_all(&tmp).await?;
    let cache = app.settings.data.join("files/cache");
    tokio::fs::create_dir_all(&cache).await?;

    let files = Arc::new(Files {
        store: store::open(&app.settings).await?,
        tmp,
        cache,
        pictures: pictures::render_slots(),
        lines: Default::default(),
        buckets: ArcSwap::from_pointee(Buckets::load(&app.db().await?).await?),
        uploads: Semaphore::new(limits.uploads),
        sweep: Notify::new(),
        link_key: derive_link_key(&app.settings.secret),
        refused: AtomicU64::new(0),
        limits,
        app: app.clone(),
    });

    tokio::spawn(sweep_forever(Arc::downgrade(&files), files.limits.sweep));
    Ok(routes::router(files))
}

/// How many files there are and how many bytes they hold together, for the overview in Studio.
pub async fn totals(app: &App) -> Result<(i64, i64)> {
    let row = app
        .db()
        .await?
        .query_one(
            "SELECT count(*), coalesce(sum(size), 0)::bigint FROM files.objects",
            &[],
        )
        .await?;
    Ok((row.get(0), row.get(1)))
}
