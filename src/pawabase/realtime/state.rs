//! What every part of the realtime service shares: the one long-lived `Realtime` value.
//!
//! It is built once when the server starts. Handlers get it as axum state, connections hold a
//! copy of the `Arc`, and the jobs hold a weak one, so that they end when the project does.

use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
};

use crate::engine::{App, Error, Result};
use arc_swap::ArcSwap;
use axum::{extract::State, http::StatusCode};
use serde::Serialize;

use crate::realtime::{
    channels::rule_set::RuleSet,
    connections::connection::Connection,
    hub::{delivery::Fanout, registry::Hub},
    limits::Limits,
    live::registry::Live,
};

/// How handlers receive the service.
pub type RealtimeState = State<Arc<Realtime>>;

/// The realtime service of one project.
pub struct Realtime {
    pub(crate) app: Arc<App>,
    pub(crate) limits: Limits,
    pub(crate) hub: Hub,
    pub(crate) fanout: Box<dyn Fanout>,
    pub(crate) rules: ArcSwap<RuleSet>,
    pub(crate) live: Live,
    /// Channels that kept something since the last tidying, and how much they keep.
    pub(crate) kept: Mutex<HashMap<String, i32>>,
}

impl Realtime {
    /// A connection ended: its live queries and its channels let go of it.
    pub(crate) fn gone(&self, conn: &Connection) {
        Live::close_all(self, conn);
        self.hub.drop(conn);
    }

    /// The rules changed: they hold for who is connected already, too.
    pub(crate) async fn read_rules(&self) -> Result<()> {
        self.rules.store(Arc::new(RuleSet::load(&self.app.db().await?).await?));
        for conn in self.hub.all() {
            self.check_channels(&conn);
        }
        Ok(())
    }
}

/// Refuses a value whose JSON is larger than `most` bytes. An empty one (`null`, `{}`) always
/// passes.
pub(crate) fn too_large(value: &impl Serialize, most: usize, what: &str) -> Result<()> {
    let size = serde_json::to_vec(value).map_or(usize::MAX, |v| v.len());
    if size > most && size > 4 {
        return Err(Error::new(
            StatusCode::PAYLOAD_TOO_LARGE,
            "payload_too_large",
            format!("{what} can have {most} bytes at most."),
        ));
    }
    Ok(())
}
