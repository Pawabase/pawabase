//! Hearing what other connections say with `notify`.

use super::{errors, tls::Tls};
use crate::{Error, Result};
use std::future::poll_fn;
use tokio::sync::mpsc;
use tokio_postgres::{AsyncMessage, Client, Config};

/// Words waiting to be read. When there are more, the database keeps them.
const WAITING: usize = 1024;

/// Hears a channel. See [`Db::listen`](crate::Db::listen).
pub struct Listener {
    from: mpsc::Receiver<Result<String>>,
    /// Dropping it closes the connection.
    _client: Client,
}

impl Listener {
    pub(super) async fn new(config: &Config, tls: Tls, channel: &str) -> Result<Self> {
        let (client, mut line) = config.connect(tls).await.map_err(errors::connecting)?;
        let (to, from) = mpsc::channel(WAITING);
        tokio::spawn(async move {
            while let Some(message) = poll_fn(|context| line.poll_message(context)).await {
                let word = match message {
                    Ok(AsyncMessage::Notification(said)) => Ok(said.payload().to_owned()),
                    Ok(_) => continue,
                    Err(error) => Err(errors::query(error)),
                };
                if to.send(word).await.is_err() {
                    break;
                }
            }
        });
        let channel = channel.replace('"', "\"\"");
        client.batch_execute(&format!("listen \"{channel}\"")).await.map_err(errors::query)?;
        Ok(Self { from, _client: client })
    }

    /// The next word that was said, or an error when the connection is lost. Listen again then.
    pub async fn next(&mut self) -> Result<String> {
        match self.from.recv().await {
            Some(word) => word,
            None => Err(Error::unavailable("The database closed the connection.")),
        }
    }
}
