//! What runs beside the requests, and hearing from other servers of the same project.

use std::{sync::Arc, time::Duration};

use anyhow::{Context, Result};
use futures::{StreamExt, stream};
use tokio::io::{AsyncRead, AsyncWrite};
use tokio_postgres::{AsyncMessage, Client, Connection, NoTls, Socket, config::SslMode};

use super::{App, Changed};
use crate::engine::{db, events::Events, jobs::Jobs};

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

    /// Listens on a connection of its own, outside the pool: one that listens cannot be lent out.
    async fn hear(&self) -> Result<()> {
        let config = db::config(&self.settings, None)?;
        if config.get_ssl_mode() == SslMode::Require {
            let (client, line) = config.connect(db::tls()).await.context("listening")?;
            self.follow(client, line).await?;
        } else {
            let (client, line) = config.connect(NoTls).await.context("listening")?;
            self.follow(client, line).await?;
        }
        anyhow::bail!("the database closed it")
    }

    /// Reads what comes in on `line` until it is closed.
    async fn follow<T>(&self, client: Client, mut line: Connection<Socket, T>) -> Result<()>
    where
        T: AsyncRead + AsyncWrite + Unpin,
    {
        let mut news = stream::poll_fn(move |context| line.poll_message(context));
        // The connection only moves while it is read, so the question is asked and the line read
        // side by side.
        {
            let ask = client.batch_execute("LISTEN pb_config");
            tokio::pin!(ask);
            loop {
                tokio::select! {
                    done = &mut ask => {
                        done?;
                        break;
                    }
                    _ = news.next() => {}
                }
            }
        }
        // Whatever was said while nobody listened is lost, so everything is read again.
        for what in [Changed::Keys, Changed::Catalog] {
            self.read_again(what).await?;
        }
        let _ = self.news.send(String::new());

        while let Some(message) = news.next().await {
            if let AsyncMessage::Notification(notification) = message? {
                match notification.payload() {
                    "keys" => self.read_again(Changed::Keys).await?,
                    "catalog" => self.read_again(Changed::Catalog).await?,
                    word => {
                        let _ = self.news.send(word.to_owned());
                    }
                }
            }
        }
        // Held until here: dropping the client closes the line.
        drop(client);
        Ok(())
    }
}
