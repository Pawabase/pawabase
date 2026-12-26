//! Everyone who asked the same thing as the same person. They share one reading.

use std::{
    collections::HashMap,
    sync::{
        Arc, Mutex,
        atomic::{AtomicU64, Ordering},
    },
};

use kernel::Ctx;
use serde_json::json;
use tokio::sync::Notify;

use crate::{
    connections::{connection::Connection, identity::Identity},
    live::query::LiveQuery,
};

/// One connection's live query. `last` is the sha256 of the answer it was last sent.
pub(crate) struct QueryHolder {
    pub(crate) conn: Arc<Connection>,
    pub(crate) last: Option<String>,
}

/// Everyone who asked the same thing as the same person.
pub(crate) struct QueryGroup {
    pub(crate) asked: LiveQuery,
    pub(crate) ctx: Ctx,
    pub(crate) holders: Mutex<HashMap<(String, String), QueryHolder>>,
    pub(crate) changes: AtomicU64,
    pub(crate) wake: Notify,
}

impl QueryGroup {
    /// Notes a change, and wakes the reader.
    pub(crate) fn touch(&self) {
        self.changes.fetch_add(1, Ordering::AcqRel);
        self.wake.notify_one();
    }
}

/// What two live queries must have in common to share a reading: the query, and everything about
/// the caller that a policy can see.
pub(crate) fn group_key(asked: &LiveQuery, who: &Identity) -> String {
    json!([
        asked.table,
        asked.params,
        asked.limit,
        asked.offset,
        who.service(),
        who.ctx.caller,
        who.ctx.ip
    ])
    .to_string()
}

/// An answer as a frame, for the holder who calls the query `id`.
pub(crate) fn result_frame(id: &str, body: &str) -> String {
    format!(
        "{{\"type\":\"query_result\",\"id\":{},{}",
        json!(id),
        &body[1..]
    )
}
