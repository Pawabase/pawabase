//! `/realtime/v1`: channels, presence, changes to tables and live queries, over WebSockets and event streams.

mod changes;
mod conn;
mod history;
mod http;
mod hub;
mod limits;
mod live;
mod manage;
mod rules;
mod session;
mod socket;
mod watch;
mod who;

use std::{collections::HashMap, sync::{Arc, Mutex, MutexGuard, Weak}, time::{Duration, Instant}};
use arc_swap::ArcSwap;
use axum::{Router, routing::{get, post, put}};
use kernel::{App, Error, Result, db::Migrations};
use tokio::sync::broadcast::error::RecvError;
use crate::{conn::{Conn, code}, hub::{Fanout, Here, Hub}, live::Live, rules::Rules};
pub use limits::Limits;
pub use rules::check_defaults;

pub const MIGRATIONS: Migrations = &[("realtime/0001_realtime", include_str!("../migrations/0001_realtime.sql")), ("realtime/0002_limits", include_str!("../migrations/0002_limits.sql"))];
const TIDY: Duration = Duration::from_secs(60);

pub struct Realtime {
    app: Arc<App>,
    limits: Limits,
    hub: Hub,
    fanout: Box<dyn Fanout>,
    rules: ArcSwap<Rules>,
    live: Live,
    /// Channels that kept something since the last tidying, and how much they keep.
    kept: Mutex<HashMap<String, i32>>,
}
fn held<T>(lock: &Mutex<T>) -> MutexGuard<'_, T> { lock.lock().unwrap_or_else(|e| e.into_inner()) }
fn too_large(value: &impl serde::Serialize, most: usize, what: &str) -> Result<()> {
    let size = serde_json::to_vec(value).map_or(usize::MAX, |v| v.len());
    if size > most && size > 4 { return Err(Error::new(axum::http::StatusCode::PAYLOAD_TOO_LARGE, "payload_too_large", format!("{what} can have {most} bytes at most."))); }
    Ok(())
}

pub async fn install(app: &Arc<App>) -> anyhow::Result<Router<Arc<App>>> { install_with(app, Limits::default()).await }
async fn start(app: &Arc<App>, limits: Limits) -> anyhow::Result<Arc<Realtime>> {
    let rules = Rules::load(&app.db().await?).await?;
    let rt = Arc::new(Realtime { app: app.clone(), hub: Hub::default(), fanout: Box::new(Here), rules: ArcSwap::from_pointee(rules), live: Live::default(), kept: Mutex::default(), limits });
    app.share(rt.clone());
    tokio::spawn(settings_changed(Arc::downgrade(&rt), app.news.subscribe()));
    tokio::spawn(hear(rt.clone(), app.events.listen()));
    tokio::spawn(sweep(Arc::downgrade(&rt)));
    Ok(rt)
}
pub async fn install_with(app: &Arc<App>, limits: Limits) -> anyhow::Result<Router<Arc<App>>> {
    let rt = start(app, limits).await?;
    macro_rules! with { ($handler:path, $($arg:ident: $ty:ty),*) => {{ let rt = rt.clone(); move |$($arg: $ty),*| $handler(rt, $($arg),*) }} }
    use axum::{Json, extract::{Path, Query, State, WebSocketUpgrade}, http::{Extensions, HeaderMap, Uri}};
    use kernel::{Admin, Ctx, Open};
    type S = State<Arc<App>>;
    Ok(Router::new()
        .route("/realtime/v1/socket", get(with!(socket::open, a: S, b: Open, c: Extensions, d: HeaderMap, e: Uri, f: WebSocketUpgrade)))
        // Studio's page has its own address for it
        .route("/studio/ws/realtime", get(with!(socket::open, a: S, b: Open, c: Extensions, d: HeaderMap, e: Uri, f: WebSocketUpgrade)))
        .route("/realtime/v1/manage/connections", get(with!(watch::connections, a: Admin)))
        .route("/realtime/v1/manage/connections/{id}", axum::routing::delete(with!(watch::disconnect, a: Admin, b: Path<String>)))
        .route("/realtime/v1/manage/live", get(with!(watch::channels, a: Admin)))
        .route("/realtime/v1/manage/live/{channel}", get(with!(watch::channel, a: Admin, b: HeaderMap, c: Uri, d: Path<String>, e: Query<http::Limit>)))
        .route("/realtime/v1/manage/live/{channel}/subscribers", axum::routing::delete(with!(watch::clear, a: Admin, b: Path<String>)))
        .route("/realtime/v1/manage/live/{channel}/subscribers/{id}", axum::routing::delete(with!(watch::remove, a: Admin, b: Path<(String, String)>)))
        .route("/realtime/v1/manage/activity", get(with!(watch::activity, a: Admin)))
        .route("/realtime/v1/sse", get(with!(http::listen, a: S, b: Ctx, c: Query<http::Channels>, d: HeaderMap, e: Uri)))
        .route("/realtime/v1/publish", post(with!(http::publish, a: S, b: Ctx, c: HeaderMap, d: Uri, e: Json<http::Publish>)))
        .route("/realtime/v1/channels/{channel}/presence", get(with!(http::presence, a: S, b: Ctx, c: Path<String>, d: HeaderMap, e: Uri)))
        .route("/realtime/v1/channels/{channel}/history", get(with!(http::history, a: S, b: Ctx, c: Path<String>, d: Query<http::Limit>, e: HeaderMap, f: Uri)))
        .route("/realtime/v1/manage/channels", get(manage::rules))
        .route("/realtime/v1/manage/channels/{pattern}", put(with!(manage::put_rule, a: S, b: Admin, c: Path<String>, d: Json<manage::Given>)).delete(with!(manage::delete_rule, a: S, b: Admin, c: Path<String>)))
        .route("/realtime/v1/manage/active", get(with!(manage::active, a: Admin, b: Query<manage::Page>)))
        .route("/realtime/v1/manage/stats", get(with!(manage::stats, a: Admin))))
}

/// What the project's realtime is doing, for the numbers that are kept.
pub fn numbers(app: &App) -> Vec<(&'static str, f64)> {
    let Some(rt) = app.shared::<Realtime>() else { return vec![] };
    let s = rt.hub.stats();
    let n = |name: &str| s[name].as_f64().unwrap_or(0.0);
    vec![("realtime_connections", n("connections")), ("realtime_delivered", n("delivered")), ("realtime_dropped", n("dropped")), ("realtime_denied", n("refused")), ("realtime_failed", 0.0)]
}
impl Realtime {
    fn gone(&self, conn: &Conn) { Live::close_all(self, conn); self.hub.drop(conn); }
    /// The rules changed: they hold for who is connected already, too.
    async fn read_rules(&self) -> Result<()> {
        self.rules.store(Arc::new(Rules::load(&self.app.db().await?).await?));
        for conn in self.hub.all() { self.check_channels(&conn); }
        Ok(())
    }
}

/// Studio's settings for channels, saved by any server.
async fn settings_changed(rt: Weak<Realtime>, mut news: tokio::sync::broadcast::Receiver<String>) {
    loop {
        let again = match news.recv().await { Ok(word) => word.is_empty() || word == "realtime", Err(RecvError::Lagged(_)) => true, Err(RecvError::Closed) => return };
        let Some(rt) = rt.upgrade() else { return };
        if again && let Err(error) = rt.read_rules().await { tracing::warn!(%error, "the rules of channels could not be read again"); }
    }
}
/// Changes to tables, as they are told.
async fn hear(rt: Arc<Realtime>, mut news: tokio::sync::broadcast::Receiver<Arc<kernel::events::Event>>) {
    loop {
        match news.recv().await {
            Ok(event) => changes::tell(&rt, &event),
            Err(RecvError::Lagged(missed)) => { tracing::warn!(missed, "changes came faster than they could be told; listeners read again"); changes::missed(&rt); }
            Err(RecvError::Closed) => return,
        }
    }
}
/// Closes connections whose token ran out or was taken back, and checks channels again after the project's keys or policies changed.
async fn sweep(rt: Weak<Realtime>) {
    let Some(first) = rt.upgrade() else { return };
    let every = first.limits.sweep;
    let (mut keys, mut catalog, mut tidied) = (first.app.keys(), first.app.catalog(), Instant::now());
    drop(first);
    loop {
        tokio::time::sleep(every).await;
        let Some(rt) = rt.upgrade() else { return };
        let (new_keys, new_catalog, now) = (rt.app.keys(), rt.app.catalog(), chrono::Utc::now().timestamp());
        let (ask, check) = (!Arc::ptr_eq(&keys, &new_keys), !Arc::ptr_eq(&catalog, &new_catalog));
        (keys, catalog) = (new_keys, new_catalog);
        for conn in rt.hub.all() {
            let who = conn.who();
            if who.until.is_some_and(|until| until < now) { conn.close(code::TOKEN, "the access token ran out"); continue; }
            if ask {
                if let Err(error) = who.token_good(&rt.app) { conn.close(code::TOKEN, error.message); continue; }
                if !who.key_good(&rt.app) { conn.close(code::NO_KEY, "the API key was taken back"); continue; }
            }
            if check { rt.check_channels(&conn); }
        }
        if tidied.elapsed() >= TIDY {
            tidied = Instant::now();
            let kept: Vec<(String, i32)> = held(&rt.kept).drain().collect();
            if let Err(error) = history::tidy(&rt.app, &kept).await { tracing::warn!(%error, "old messages could not be tidied up"); }
        }
    }
}
