//! What runs beside the requests, and hearing from other servers of the same project.

use std::{sync::Arc, time::Duration};

use super::{App, CHANNEL, Changed};
use crate::engine::{Result, events::Events, jobs::Jobs};

const CONNECT_AGAIN: Duration = Duration::from_secs(2);
const SWEEP_EVERY: Duration = Duration::from_secs(600);

impl App {
    /// Starts sending events, working off the queue, tidying up and listening to other servers.
    /// Runs until the program ends.
    pub fn work(self: &Arc<Self>) {
        tokio::spawn(Events::run(self.clone()));
        tokio::spawn(Jobs::run(self.clone()));
        let app = self.clone();
        tokio::spawn(async move {
            loop {
                if let Err(error) = app.hear().await {
                    tracing::warn!(
                        error = %format!("{error:#}"),
                        "lost the line to the database; trying again"
                    );
                }
                tokio::time::sleep(CONNECT_AGAIN).await;
            }
        });
        let app = self.clone();
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(SWEEP_EVERY).await;
                if let Err(error) = Jobs::sweep(&app).await {
                    tracing::warn!(error = %format!("{error:#}"), "could not tidy up");
                }
            }
        });
    }

    /// Hears what other servers of this project say, until the connection is lost.
    async fn hear(&self) -> Result<()> {
        let mut news = self.db.listen(CHANNEL).await?;
        // Whatever was said while nobody listened is lost, so everything is read again.
        for what in [Changed::Keys, Changed::Catalog] {
            self.read_again(what).await?;
        }
        let _ = self.news.send(String::new());
        loop {
            match news.next().await?.as_str() {
                "keys" => self.read_again(Changed::Keys).await?,
                "catalog" => self.read_again(Changed::Catalog).await?,
                word => {
                    let _ = self.news.send(word.to_owned());
                }
            }
        }
    }
}
