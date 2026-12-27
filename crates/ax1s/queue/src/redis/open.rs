//! Opening a queue in Redis: its options, and the connection that wakes workers.

use super::{
    Redis,
    link::{Link, Patience},
};
use crate::{
    Error, Queue, Result, Signal,
    job::check,
    store::{KEEP_FAILED, Pending},
};
use ax1s_core::{Backoff, IntoDuration};
use futures_util::StreamExt;
use redis::{Client, ErrorKind, RedisResult};
use std::{future::IntoFuture, time::Duration};

/// A queue in Redis that is about to be opened. See [`Queue::redis`].
#[must_use = "it is not opened until you `await` it"]
pub struct OpenRedis {
    url: String,
    prefix: String,
    keep_failed: Duration,
}

impl OpenRedis {
    pub(crate) fn new(url: String) -> Self {
        Self { url, prefix: "ax1s".into(), keep_failed: KEEP_FAILED }
    }

    /// Keeps the jobs apart from those of other apps in the same Redis. `ax1s` unless you say so.
    pub fn prefix(mut self, prefix: impl Into<String>) -> Self {
        self.prefix = prefix.into();
        self
    }

    /// Removes failed jobs after this long. 30 days unless you say so.
    pub fn keep_failed(mut self, time: impl IntoDuration) -> Self {
        self.keep_failed = time.into_duration();
        self
    }

    async fn open(self) -> Result<Queue> {
        check("a prefix", &self.prefix, 100)?;
        if self.prefix.contains(['{', '}']) {
            return Err(Error::invalid("A prefix cannot have braces."));
        }
        // A program with two libraries of encryption, or none chosen, would panic. One that was
        // chosen already stays.
        #[cfg(feature = "tls")]
        #[allow(deprecated)] // `ring` builds everywhere without other tools.
        let _ = rustls::crypto::ring::default_provider().install_default();
        let patience = Patience {
            connect: Duration::from_secs(5),
            answer: Duration::from_secs(20),
            retries: 6,
        };
        let (client, connection) = Link::open(&self.url, patience).await.map_err(|error| {
            let wrong = error.kind() == ErrorKind::InvalidClientConfig;
            let error = Error::from(error);
            if wrong {
                Error::invalid("This is not an address of a Redis server.").because(error)
            } else {
                Error::unavailable("Redis cannot be reached.").because(error)
            }
        })?;
        // The braces put all keys in one slot of a Redis Cluster, where a script can use them.
        let root = format!("{{{}}}:", self.prefix);
        Ok(Queue::new(Redis::new(client, connection, root, self.keep_failed)))
    }
}

impl IntoFuture for OpenRedis {
    type Output = Result<Queue>;
    type IntoFuture = Pending<'static, Queue>;

    fn into_future(self) -> Self::IntoFuture {
        Box::pin(self.open())
    }
}

/// Rings the bell when Redis says that there are jobs, for as long as it is not stopped.
pub async fn listen(client: Client, channel: String, signal: Signal) {
    let backoff = Backoff::new("100ms", "5s");
    let mut failures = 0;
    loop {
        if let Err(error) = hear(&client, &channel, &signal, &mut failures).await {
            tracing::warn!(%error, "Redis cannot wake the workers now; they look by themselves");
        }
        failures += 1;
        tokio::time::sleep(backoff.wait(failures)).await;
    }
}

async fn hear(
    client: &Client,
    channel: &str,
    signal: &Signal,
    failures: &mut u32,
) -> RedisResult<()> {
    let mut connection = client.get_async_pubsub().await?;
    connection.subscribe(channel).await?;
    *failures = 0;
    // For what was pushed before we listened.
    signal.ring();
    let mut messages = connection.on_message();
    while messages.next().await.is_some() {
        signal.ring();
    }
    Ok(())
}
