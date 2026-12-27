//! Waking workers that have nothing to do.

use std::sync::Arc;
use tokio::sync::watch;

/// A bell. A store rings it when there may be something to take, and workers listen to it.
///
/// Clones are the same bell. A ring between two calls of [`Listener::heard`] is not lost.
#[derive(Debug, Clone)]
pub struct Signal(Arc<watch::Sender<()>>);

/// Hears one [`Signal`].
#[derive(Debug)]
pub struct Listener(watch::Receiver<()>);

impl Signal {
    /// A new bell.
    pub fn new() -> Self {
        Self(Arc::new(watch::Sender::new(())))
    }

    /// Wakes everyone who listens.
    pub fn ring(&self) {
        self.0.send_replace(());
    }

    /// Listens from now on.
    pub fn listen(&self) -> Listener {
        Listener(self.0.subscribe())
    }
}

impl Default for Signal {
    fn default() -> Self {
        Self::new()
    }
}

impl Listener {
    /// Waits for a ring, or returns at once when there was one since the last call.
    pub async fn heard(&mut self) {
        if self.0.changed().await.is_err() {
            // The bell is gone, so it will never ring again.
            std::future::pending::<()>().await;
        }
    }
}
