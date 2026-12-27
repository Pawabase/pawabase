//! Reads the rules of channels again when any server saved them.

use std::sync::Weak;

use tokio::sync::broadcast::{Receiver, error::RecvError};

use crate::realtime::state::Realtime;

/// Studio's settings for channels, saved by any server.
pub(crate) async fn follow_settings(realtime: Weak<Realtime>, mut news: Receiver<String>) {
    loop {
        let again = match news.recv().await {
            Ok(word) => word.is_empty() || word == "realtime",
            Err(RecvError::Lagged(_)) => true,
            Err(RecvError::Closed) => return,
        };
        let Some(realtime) = realtime.upgrade() else {
            return;
        };
        if again && let Err(error) = realtime.read_rules().await {
            tracing::warn!(%error, "the rules of channels could not be read again");
        }
    }
}
