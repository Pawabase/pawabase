//! What runs beside the requests, and hearing from other servers of the same project.

use std::{
    sync::Arc,
    time::{Duration, Instant},
};

use super::{App, CHANNEL, Changed};
use crate::engine::{Result, events::Events, jobs::Jobs};

const CONNECT_AGAIN: Duration = Duration::from_secs(2);
/// How often the tables are looked at for changes nobody told us about.
const LOOK: Duration = Duration::from_secs(3);
/// At most this part of the time goes into looking, however many tables there are.
const LOOKING: u32 = 50;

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
            let mut pause = LOOK;
            loop {
                tokio::time::sleep(pause).await;
                let began = Instant::now();
                if let Err(error) = app.notice().await {
                    tracing::warn!(error = error.message, "could not look for changed tables");
                }
                pause = LOOK.max(began.elapsed() * LOOKING);
            }
        });
        self.every("10m", "old jobs and events", |app| async move { Jobs::sweep(&app).await });
        self.keep_up();
    }

    /// Hears what other servers of this project say, until the connection is lost.
    async fn hear(&self) -> Result<()> {
        let mut news = self.db.listen(CHANNEL).await?;
        // Whatever was said while nobody listened is lost, so everything is read again.
        for what in [Changed::Keys, Changed::Catalog, Changed::Plan] {
            self.read_again(what).await?;
        }
        let _ = self.news.send(String::new());
        loop {
            match news.next().await?.as_str() {
                "keys" => self.read_again(Changed::Keys).await?,
                "catalog" => self.read_again(Changed::Catalog).await?,
                "plan" => self.read_again(Changed::Plan).await?,
                word => {
                    let _ = self.news.send(word.to_owned());
                }
            }
        }
    }
}
