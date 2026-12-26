//! Which websites may call this project from a browser, and the project's own settings.

use std::sync::Arc;

use arc_swap::ArcSwap;
use kernel::App;
use serde::{Deserialize, Serialize};
use tokio::sync::broadcast::error::RecvError;

/// The project's own settings, changed in Studio and stored as the setting `project`.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(default)]
pub struct Project {
    pub name: String,
    pub allowed_origins: Vec<String>,
}

/// Reads the project's settings. Before anyone changed them they are empty, which is not an error.
pub async fn project(app: &App) -> kernel::Result<Project> {
    Ok(app
        .setting("project")
        .await?
        .and_then(|value| serde_json::from_value(value).ok())
        .unwrap_or_default())
}

/// The websites that may ask, held in memory because every request from a browser needs them.
pub struct Origins(ArcSwap<Vec<String>>);

impl Origins {
    /// Reads the list, shares it with the app and keeps it fresh.
    ///
    /// Another server of the same project may change the settings, so this listens to the app's
    /// news. The empty word means news may have been missed, and everything is read again.
    pub async fn follow(app: &Arc<App>) -> kernel::Result<Arc<Self>> {
        let origins = Arc::new(Self(ArcSwap::default()));
        origins.read(app).await?;
        app.share(origins.clone());

        let mut news = app.news.subscribe();
        let (follower_app, follower) = (app.clone(), origins.clone());
        tokio::spawn(async move {
            loop {
                match news.recv().await {
                    Ok(word) if word.is_empty() || word == "project" => {
                        let _ = follower.read(&follower_app).await;
                    }
                    Err(RecvError::Closed) => return,
                    _ => {}
                }
            }
        });
        Ok(origins)
    }

    /// Reads the list again: what Studio saved, and what the server was started with.
    pub async fn read(&self, app: &App) -> kernel::Result<()> {
        let mut all = project(app).await?.allowed_origins;
        all.extend(app.settings.allowed_origins.iter().cloned());
        self.0.store(Arc::new(all));
        Ok(())
    }

    /// Whether a page at `origin` may ask. `own` is the project's own address.
    ///
    /// With nothing written down every website may ask. That is safe here: keys and policies
    /// decide what it gets, and nothing goes by cookies, which a browser would send by itself.
    pub fn allow(&self, origin: &str, own: &str) -> bool {
        let all = self.0.load();
        all.is_empty()
            || origin == own
            || all
                .iter()
                .any(|allowed| allowed == "*" || allowed.trim_end_matches('/') == origin)
    }
}
