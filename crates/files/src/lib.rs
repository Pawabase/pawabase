//! `/storage/v1`: buckets of files, kept in a folder or in S3; links to them; pictures in other sizes.

mod bucket;
mod links;
mod list;
mod manage;
mod names;
mod object;
mod picture;
mod serve;
mod shares;
mod sniff;
mod store;
mod sweep;
mod upload;

use std::{path::PathBuf, sync::{Arc, atomic::AtomicU64}, time::Duration};
use arc_swap::ArcSwap;
use axum::{Router, extract::DefaultBodyLimit, routing::{self, get, post}};
use kernel::{App, Result, db::Migrations};
use tokio::sync::{Notify, Semaphore};
use crate::{bucket::Buckets, store::Store};

pub const MIGRATIONS: Migrations = &[("files/0001_files", include_str!("../migrations/0001_files.sql")), ("files/0002_options", include_str!("../migrations/0002_options.sql"))];

#[derive(Clone, Debug)]
pub struct Limits {
    /// Files coming in at once; more wait a little and are then asked to come back.
    pub uploads: usize,
    /// How long an upload may send nothing.
    pub idle: Duration,
    /// How long the bytes of a file that was replaced or deleted stay, for those still reading them.
    pub linger: Duration,
    pub sweep: Duration,
}
impl Default for Limits { fn default() -> Self { Self { uploads: 64, idle: Duration::from_secs(60), linger: Duration::from_secs(60), sweep: Duration::from_secs(30) } } }

pub struct Files {
    app: Arc<App>,
    limits: Limits,
    store: Arc<dyn Store>,
    /// Files on their way in.
    tmp: PathBuf,
    /// Pictures made of others.
    cache: PathBuf,
    pictures: Arc<Semaphore>,
    /// A bucket's own line for its pictures, and how long the line is.
    lines: std::sync::Mutex<std::collections::HashMap<String, (usize, Arc<Semaphore>)>>,
    buckets: ArcSwap<Buckets>,
    uploads: Semaphore,
    sweep: Notify,
    link_key: [u8; 32],
    refused: AtomicU64,
}

pub async fn install(app: &Arc<App>) -> anyhow::Result<Router<Arc<App>>> { install_with(app, Limits::default()).await }
pub async fn install_with(app: &Arc<App>, limits: Limits) -> anyhow::Result<Router<Arc<App>>> {
    let tmp = app.settings.data.join("files/tmp");
    tokio::fs::create_dir_all(&tmp).await?;
    let cache = app.settings.data.join("files/cache");
    tokio::fs::create_dir_all(&cache).await?;
    let files = Arc::new(Files {
        store: store::open(&app.settings).await?, tmp, cache, pictures: picture::line(), lines: Default::default(), buckets: ArcSwap::from_pointee(Buckets::load(&app.db().await?).await?),
        uploads: Semaphore::new(limits.uploads), sweep: Notify::new(), link_key: links::key(&app.settings.secret), refused: AtomicU64::new(0), limits, app: app.clone(),
    });
    tokio::spawn(sweep::run(Arc::downgrade(&files), files.limits.sweep));
    // sizes are the buckets' to limit, and nothing of a file is held in memory
    let object = get(object::get).put(object::put).post(object::put).delete(object::delete).layer(DefaultBodyLimit::disable());
    Ok(Router::new()
        .route("/storage/v1/signed/{bucket}/{*key}", get(links::open).put(links::put).layer(DefaultBodyLimit::disable()))
        .route("/storage/v1/sign/{bucket}/{*key}", post(links::sign))
        .route("/storage/v1/complete/{bucket}/{*key}", post(links::complete))
        .route("/storage/v1/share/{token}", get(shares::open))
        .route("/storage/v1/buckets", get(list::buckets))
        .route("/storage/v1/object/{bucket}/{*key}", object)
        .route("/storage/v1/files/{bucket}/{*key}", get(object::show))
        .route("/storage/v1/list/{bucket}", get(list::files))
        .route("/storage/v1/move/{bucket}/{*key}", post(object::rename))
        .route("/storage/v1/copy/{bucket}/{*key}", post(object::copy))
        .route("/storage/v1/manage/buckets", get(manage::buckets).post(manage::create))
        .route("/storage/v1/manage/buckets/{bucket}", get(manage::bucket).patch(manage::change).delete(manage::delete))
        .route("/storage/v1/manage/buckets/{bucket}/objects", get(manage::objects))
        .route("/storage/v1/manage/buckets/{bucket}/shares", get(shares::list).post(shares::make))
        .route("/storage/v1/manage/buckets/{bucket}/shares/{id}", routing::delete(shares::end))
        .route("/storage/v1/manage/stats", get(manage::stats))
        .with_state(files))
}
/// How many files there are and how much they hold, for the overview.
pub async fn totals(app: &App) -> Result<(i64, i64)> {
    let row = app.db().await?.query_one("SELECT count(*), coalesce(sum(size), 0)::bigint FROM files.objects", &[]).await?;
    Ok((row.get(0), row.get(1)))
}
