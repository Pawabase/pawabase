//! Reads a group's query again after each change, until nobody holds it.

use std::{
    sync::{Arc, atomic::Ordering},
    time::Duration,
};

use crate::engine::crypto::sha256;
use serde_json::json;

use crate::realtime::{
    live::{
        group::{QueryGroup, result_frame},
        registry::Live,
    },
    locks::held,
    state::Realtime,
};

impl Live {
    /// Reads a group's query again after each change, until nobody holds it.
    ///
    /// Changes are gathered for a moment first. A refusal closes the live query; anything else
    /// is tried again, ever later.
    pub(crate) async fn follow(realtime: Arc<Realtime>, key: String, group: Arc<QueryGroup>) {
        let mut failed = 0;
        loop {
            group.wake.notified().await;
            tokio::time::sleep(realtime.limits.debounce).await;
            if held(&group.holders).is_empty() {
                return;
            }
            match realtime.live.evaluate(&realtime.app, &group).await {
                Ok(body) => {
                    failed = 0;
                    let hash = sha256(&body);
                    for ((_, id), holder) in held(&group.holders).iter_mut() {
                        // one without a last answer is waiting for its first
                        if holder.last.as_ref().is_none_or(|last| *last == hash) {
                            continue;
                        }
                        holder.conn.send(&result_frame(id, &body).into());
                        holder.last = Some(hash.clone());
                        realtime.live.sent.fetch_add(1, Ordering::Relaxed);
                    }
                }
                Err(error) if error.status.is_client_error() && error.status.as_u16() != 429 => {
                    held(&realtime.live.groups).retain(|k, g| k != &key || !Arc::ptr_eq(g, &group));
                    for ((_, id), holder) in held(&group.holders).drain() {
                        held(&holder.conn.queries).remove(&id);
                        holder.conn.say(
                            json!({"type": "query_closed", "id": id, "reason": error.message}),
                        );
                    }
                    return;
                }
                Err(_) => {
                    tokio::time::sleep(Duration::from_secs([1, 2, 5, 10, 30][failed.min(4)])).await;
                    failed += 1;
                    group.wake.notify_one();
                }
            }
        }
    }
}
