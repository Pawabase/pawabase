//! `/functions/v1` and `/webhooks/v1`: people's own code, run in sandboxes, and what starts it.
//!
//! Two processes. Core has the addresses, the queue and the database. The functions process
//! ([`process`]) has only Spin, and is started by Core when a function is first called
//! ([`runtime`]). What a function asks of the project comes back to Core ([`bridge`]).
//!
//! How the folders are laid out:
//!
//! - `routes`: every address, and the handlers behind them.
//! - `deploy`: from TypeScript and npm packages to the one script the runner takes.
//! - `execution`: running a function once, whoever or whatever asked for it.
//! - `runtime`, `process` and `wire`: the functions process, from Core's side, from its own, and
//!   what the two say to each other.
//! - `bridge`, `sql` and `cache`: what a running function may ask for.
//! - `queue`, `triggers` and `webhooks`: what makes functions run on their own.
//! - `state`, `store` and `history`: what is held in memory, read from the database, and written
//!   down about every call.

mod bridge;
mod cache;
mod deploy;
mod execution;
mod history;
mod jobs;
mod names;
pub mod process;
mod queue;
mod routes;
mod runtime;
mod sql;
mod state;
mod store;
mod triggers;
mod webhooks;
mod wire;

use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

use axum::Router;
use kernel::App;
use kernel::db::Migrations;

use crate::webhooks::sending;

pub use execution::asker;
pub use triggers::times::next as next_time;

/// The tables of the `fn` schema. A migration that was released is never edited: a change is a new
/// one.
pub const MIGRATIONS: Migrations = &[
    (
        "functions/0001_functions",
        include_str!("../migrations/0001_functions.sql"),
    ),
    (
        "functions/0002_studio",
        include_str!("../migrations/0002_studio.sql"),
    ),
];

/// What only tests and unusual setups change.
pub struct Options {
    /// The program that is `pawabase functions` when started with that word: this one.
    pub program: PathBuf,
    /// The functions process ends after this long without a call.
    pub idle: Duration,
    pub registry: String,
}
impl Options {
    pub fn new() -> anyhow::Result<Self> {
        Ok(Self {
            program: std::env::current_exe()?,
            idle: Duration::from_secs(600),
            registry: deploy::NPM.into(),
        })
    }
}
/// Installs the service with its usual options.
pub async fn install(app: &Arc<App>) -> anyhow::Result<Router<Arc<App>>> {
    install_with(app, Options::new()?).await
}
/// Installs the service: shares its state, starts its background work, and returns its addresses.
pub async fn install_with(app: &Arc<App>, options: Options) -> anyhow::Result<Router<Arc<App>>> {
    if !app.settings.functions.on {
        return Ok(Router::new());
    }
    let (recorder, told) = history::Recorder::new();
    let runtime = runtime::Runtime::new(&app.settings, options.program, options.idle)?;
    let functions = Arc::new(state::Functions::new(
        Arc::new(runtime),
        deploy::Builder::new(&app.settings, &options.registry)?,
        recorder,
    ));
    app.share(functions.clone());
    bridge::serve(app.clone(), &functions)?;
    app.jobs.handle(queue::RUN_JOB, queue::RunFunction);
    app.jobs
        .handle(sending::DELIVERY_JOB, sending::Send::new(app));
    app.events.sink(triggers::events::StartFunctions);
    tokio::spawn(functions.hear(app.clone()));
    tokio::spawn(queue::hear_stops(app.clone()));
    tokio::spawn(history::write(app.clone(), told));
    tokio::spawn(triggers::clock::run(app.clone()));
    tokio::spawn(jobs::sweep::run(app.clone()));
    Ok(routes::router())
}
