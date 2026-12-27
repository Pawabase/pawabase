//! Writing down how jobs ended. While one call is on its way, the next ends gather, so a busy
//! worker writes many at once, and an idle one does not wait.

use super::held::Held;
use crate::{Store, store::Settled};
use ax1s_core::Backoff;
use std::{sync::Arc, time::Duration};
use tokio::sync::mpsc::Receiver;

/// How many ends go in one call.
const BATCH: usize = 500;
/// How often it is tried when the store does not answer: for about two minutes.
const TRIES: u32 = 30;

/// Settles until all senders are gone.
pub async fn settle(store: Arc<dyn Store>, mut ended: Receiver<Settled>, held: Arc<Held>) {
    let backoff = Backoff::new("50ms", "5s");
    let mut batch = Vec::with_capacity(BATCH);
    while ended.recv_many(&mut batch, BATCH).await > 0 {
        // One order for everyone, so that two workers do not wait for each other's rows.
        batch.sort_unstable_by_key(|settled| settled.claim.id);
        let mut failures = 0;
        while let Err(error) = store.settle(&batch).await {
            failures += 1;
            if failures == TRIES {
                // Their leases run out now, and they are run again.
                tracing::error!(?error, jobs = batch.len(), "gave up writing how jobs ended");
                break;
            }
            tracing::warn!(?error, jobs = batch.len(), "cannot write how jobs ended, trying again");
            tokio::time::sleep(backoff.wait(failures).max(Duration::from_millis(10))).await;
        }
        held.remove(batch.drain(..).map(|settled| settled.claim));
    }
}
