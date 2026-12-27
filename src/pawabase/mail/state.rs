//! What the mail part holds while the server runs: the provider in use, read once and swapped whole
//! when it changes.
//!
//! Handlers receive it as [`SharedMail`]. The application is held weakly, because the application
//! also holds this through the shared `Post`: two strong references to each other would never be
//! freed.

use std::sync::{Arc, Weak};

use crate::engine::{App, Result};
use arc_swap::ArcSwap;
use axum::Extension;

use crate::mail::provider::Provider;

/// The mail part. `provider` is swapped atomically, so sending never waits for someone who is
/// changing settings.
pub struct Mail {
    pub app: Weak<App>,
    pub provider: ArcSwap<Provider>,
}

/// The mail part as a handler asks for it.
pub type SharedMail = Extension<Arc<Mail>>;

impl Mail {
    /// Reads the saved provider again. Called after a change here, and when another server says
    /// that it changed something.
    pub async fn read_again(&self, app: &App) -> Result<()> {
        self.provider.store(Arc::new(Provider::load(app).await?));
        Ok(())
    }
}
