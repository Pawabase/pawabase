//! `/realtime/v1`: channels, presence, changes to tables and live queries, over WebSockets and
//! event streams.
//!
//! # How it is laid out
//!
//! | Module | What it holds |
//! |---|---|
//! | `routes` | the address table, and one file of handlers for each resource |
//! | `connections` | one listener: who it is, its queue, and what each of its frames does |
//! | `channels` | the rules of channels, publishing, and the messages that are kept |
//! | `hub` | who is on which channel, who is present, and handing a message to all of them |
//! | `tables` | changes to tables, told to whoever may read the row |
//! | `live` | live queries: lists that are read again when their table changes |
//! | `jobs` | following settings and events, and closing what ran out |
//!
//! # How a message travels
//!
//! A publisher's message is checked against the channel's rule, kept if the rule says so, and
//! handed to the hub. The hub puts it in the queue of every listener and waits for none of them:
//! a reader that is too slow is closed, and connects again.
//!
//! Other parts of the server only use what this file exports.

// this folder is a crate of its own; inside it, `crate::realtime` still means here
use crate as realtime;
use pawabase_engine as engine;

mod channels;
mod connections;
mod hub;
mod jobs;
mod limits;
mod live;
mod locks;
mod routes;
mod state;
mod tables;

use ax1s_http::{Options, options};
use std::sync::{Arc, Mutex};

use crate::engine::{App, db::Migrations};
use arc_swap::ArcSwap;

use crate::realtime::{
    channels::rule_set::RuleSet,
    hub::{delivery::LocalFanout, registry::Hub},
    jobs::{
        events::follow_events,
        settings::follow_settings,
        sweep::{sweep_forever, tidy},
    },
    live::registry::Live,
    state::Realtime,
};

pub use crate::realtime::{channels::defaults::check_defaults, limits::Limits};

/// The schema `realtime`, step by step. The names are what the database remembers, so neither
/// they nor what they run may change once released.
pub const MIGRATIONS: Migrations = &[
    ("realtime/0001_realtime", include_str!("migrations/0001_realtime.sql")),
    ("realtime/0002_limits", include_str!("migrations/0002_limits.sql")),
];

/// Adds the realtime service to a project and gives back its addresses.
pub async fn install(app: &Arc<App>) -> anyhow::Result<Options> {
    install_with(app, Limits::default()).await
}

/// The same with limits of one's own. Tests use it to make waiting short and room small.
pub async fn install_with(app: &Arc<App>, limits: Limits) -> anyhow::Result<Options> {
    let realtime = start(app, limits).await?;
    Ok(options! { routes: [routes::router()], share: [realtime] })
}

/// Reads the rules, shares the service with the rest of the server, and starts its three jobs.
async fn start(app: &Arc<App>, limits: Limits) -> anyhow::Result<Arc<Realtime>> {
    let rules = RuleSet::load(&app.db).await?;
    let realtime = Arc::new(Realtime {
        app: app.clone(),
        hub: Hub::default(),
        fanout: Box::new(LocalFanout),
        rules: ArcSwap::from_pointee(rules),
        live: Live::default(),
        kept: Mutex::default(),
        limits,
    });
    app.share(realtime.clone());
    tokio::spawn(follow_settings(Arc::downgrade(&realtime), app.news.subscribe()));
    tokio::spawn(follow_events(realtime.clone(), app.events.listen()));
    app.every("1m", "old realtime messages", tidy);
    tokio::spawn(sweep_forever(Arc::downgrade(&realtime)));
    Ok(realtime)
}

/// What the project's realtime is doing, for the numbers that are kept. Empty when the project
/// has no realtime.
pub fn numbers(app: &App) -> Vec<(&'static str, f64)> {
    let Some(realtime) = app.shared::<Realtime>() else {
        return vec![];
    };
    let s = realtime.hub.stats();
    let n = |name: &str| s[name].as_f64().unwrap_or(0.0);
    vec![
        ("realtime_connections", n("connections")),
        ("realtime_delivered", n("delivered")),
        ("realtime_dropped", n("dropped")),
        ("realtime_denied", n("refused")),
        ("realtime_failed", 0.0),
    ]
}
