//! Follows the project's events, and tells changes to tables.

use std::sync::Arc;

use crate::engine::events::Event;
use tokio::sync::broadcast::{Receiver, error::RecvError};

use crate::realtime::{state::Realtime, tables::tell};

/// Changes to tables, as they are told.
pub(crate) async fn follow_events(realtime: Arc<Realtime>, mut news: Receiver<Arc<Event>>) {
    loop {
        match news.recv().await {
            Ok(event) => tell::tell_change(&realtime, &event),
            Err(RecvError::Lagged(missed)) => {
                tracing::warn!(
                    missed,
                    "changes came faster than they could be told; listeners read again"
                );
                tell::tell_missed(&realtime);
            }
            Err(RecvError::Closed) => return,
        }
    }
}
