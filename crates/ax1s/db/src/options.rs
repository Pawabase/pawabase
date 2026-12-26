//! How to connect.

use crate::{Db, Engine, Error, Result, engine, engine::Pool};
use ax1s_core::IntoDuration;
use std::{sync::Arc, time::Duration};

/// How to connect. Made by [`Db::options`].
///
/// ```no_run
/// # async fn example() -> ax1s_db::Result {
/// use ax1s_db::Db;
///
/// let db = Db::options("postgres://localhost/shop")
///     .connections(20)
///     .timeout("5s")
///     .log_slower_than("200ms")
///     .connect()
///     .await?;
/// # Ok(()) }
/// ```
#[derive(Clone)]
pub struct Options {
    pub(crate) url: String,
    pub(crate) connections: usize,
    pub(crate) timeout: Duration,
    pub(crate) slow: Option<Duration>,
}

impl Options {
    pub(crate) fn new(url: impl Into<String>) -> Self {
        Self {
            url: url.into(),
            connections: 10,
            timeout: Duration::from_secs(30),
            slow: None,
        }
    }

    /// The most connections at once. 10, unless you say otherwise.
    pub fn connections(mut self, most: usize) -> Self {
        self.connections = most.max(1);
        self
    }

    /// How long a query may take, and how long to wait for a free connection. 30 seconds, unless
    /// you say otherwise.
    pub fn timeout(mut self, timeout: impl IntoDuration) -> Self {
        self.timeout = timeout.into_duration();
        self
    }

    /// Writes a warning to the log for each query that takes longer. The text is logged, the
    /// values never.
    pub fn log_slower_than(mut self, limit: impl IntoDuration) -> Self {
        self.slow = Some(limit.into_duration());
        self
    }

    /// Connects, and checks that the database answers.
    pub async fn connect(self) -> Result<Db> {
        let pool: Arc<dyn Pool> = match engine::of(&self.url)? {
            #[cfg(feature = "postgres")]
            Engine::Postgres => crate::postgres::connect(&self)?,
            #[cfg(feature = "mysql")]
            Engine::MySql => crate::mysql::connect(&self)?,
            #[cfg(feature = "sqlite")]
            Engine::Sqlite => crate::sqlite::connect(&self).await?,
            #[allow(unreachable_patterns)]
            other => return Err(missing(other)),
        };
        let db = Db::new(pool, self.timeout, self.slow);
        db.check().await?;
        Ok(db)
    }
}

fn missing(engine: Engine) -> Error {
    let name = match engine {
        Engine::Postgres => "postgres",
        Engine::MySql => "mysql",
        Engine::Sqlite => "sqlite",
    };
    Error::invalid(format!("Turn on the feature `{name}` of ax1s-db to use this database."))
}
