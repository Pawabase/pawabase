//! `/functions/v1` and `/webhooks/v1`: people's own code, run in sandboxes, and what starts it.
//!
//! Two processes. Core has the addresses, the queue and the database; the functions process ([`process`]) has only Spin, and is started by Core when a
//! function is first called ([`runtime`]). What a function asks of the project comes back to Core ([`bridge`]).

mod bridge;
mod cache;
mod call;
mod deploy;
mod events;
mod history;
mod manage;
mod names;
mod page;
pub mod process;
mod queue;
mod run;
mod runtime;
mod schedule;
mod sql;
mod state;
mod webhooks;
mod wire;

use std::{path::PathBuf, sync::Arc, time::Duration};
use axum::{Router, extract::DefaultBodyLimit, routing::{any, post}};
use kernel::{App, db::Migrations};

pub use run::asker;
pub use schedule::next as next_time;

pub const MIGRATIONS: Migrations = &[("functions/0001_functions", include_str!("../migrations/0001_functions.sql")), ("functions/0002_studio", include_str!("../migrations/0002_studio.sql"))];
/// What manages functions is sent at most this much: code of 256 KB, written as JSON.
const LARGEST: usize = 8 << 20;

/// What only tests and unusual setups change.
pub struct Options {
    /// The program that is `pawabase functions` when started with that word: this one.
    pub program: PathBuf,
    /// The functions process ends after this long without a call.
    pub idle: Duration,
    pub registry: String,
}
impl Options { pub fn new() -> anyhow::Result<Self> { Ok(Self { program: std::env::current_exe()?, idle: Duration::from_secs(600), registry: deploy::NPM.into() }) } }

pub async fn install(app: &Arc<App>) -> anyhow::Result<Router<Arc<App>>> { install_with(app, Options::new()?).await }
pub async fn install_with(app: &Arc<App>, options: Options) -> anyhow::Result<Router<Arc<App>>> {
    if !app.settings.functions.on { return Ok(Router::new()); }
    let (recorder, told) = history::Recorder::new();
    let runtime = runtime::Runtime::new(&app.settings, options.program, options.idle)?;
    let functions = Arc::new(state::Functions::new(Arc::new(runtime), deploy::Builder::new(&app.settings, &options.registry)?, recorder));
    app.share(functions.clone());
    bridge::serve(app.clone(), &functions)?;
    app.jobs.handle(queue::KIND, queue::Run);
    app.jobs.handle(webhooks::outgoing::KIND, webhooks::outgoing::Send::new(app));
    app.events.sink(events::Plan);
    tokio::spawn(functions.hear(app.clone()));
    tokio::spawn(queue::hear_stops(app.clone()));
    tokio::spawn(history::write(app.clone(), told));
    tokio::spawn(schedule::run(app.clone()));
    tokio::spawn(sweep(app.clone()));
    let open = Router::new()
        .route("/functions/v1/{name}", any(call::bare)).route("/functions/v1/{name}/{*rest}", any(call::deeper))
        .route("/webhooks/v1/{name}", post(webhooks::incoming::receive))
        .layer(DefaultBodyLimit::disable()); // each has a limit of its own
    Ok(manage::router().layer(DefaultBodyLimit::max(LARGEST)).merge(open))
}
/// Lets go of what is old.
async fn sweep(app: Arc<App>) {
    loop {
        tokio::time::sleep(Duration::from_secs(900)).await;
        let done = async {
            app.db().await?.batch_execute("DELETE FROM fn.calls WHERE at < now() - interval '7 days'; DELETE FROM fn.tries WHERE at < now() - interval '30 days'").await?;
            webhooks::incoming::sweep(&app).await
        };
        if let Err(error) = done.await { tracing::warn!(%error, "old runs could not be let go of"); }
    }
}
