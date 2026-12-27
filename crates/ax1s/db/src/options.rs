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
    pub(crate) wait: Option<Duration>,
    pub(crate) slow: Option<Duration>,
    pub(crate) settings: Vec<(String, String)>,
    pub(crate) sign_in: Option<(String, String)>,
    pub(crate) forget: bool,
}

impl Options {
    pub(crate) fn new(url: impl Into<String>) -> Self {
        Self {
            url: url.into(),
            connections: 10,
            timeout: Duration::from_secs(30),
            wait: None,
            slow: None,
            settings: Vec::new(),
            sign_in: None,
            forget: false,
        }
    }

    /// The most connections at once. 10, unless you say otherwise.
    pub fn connections(mut self, most: usize) -> Self {
        self.connections = most.max(1);
        self
    }

    /// How long a query may take. 30 seconds, unless you say otherwise.
    pub fn timeout(mut self, timeout: impl IntoDuration) -> Self {
        self.timeout = timeout.into_duration();
        self
    }

    /// How long to wait for a free connection, when that is not as long as a query may take.
    pub fn wait(mut self, wait: impl IntoDuration) -> Self {
        self.wait = Some(wait.into_duration());
        self
    }

    /// A setting of every connection, such as `search_path`, `timezone` or `application_name`.
    /// For Postgres.
    pub fn setting(mut self, name: &str, value: impl ToString) -> Self {
        self.settings.push((name.to_owned(), value.to_string()));
        self
    }

    /// Signs in as someone else than the address says. For Postgres.
    pub fn sign_in(mut self, user: impl Into<String>, password: impl Into<String>) -> Self {
        self.sign_in = Some((user.into(), password.into()));
        self
    }

    /// Puts a connection back as it was before it is used again: settings, temporary tables,
    /// everything. For SQL that others wrote, and a little slower. For Postgres.
    pub fn forget(mut self) -> Self {
        self.forget = true;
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
        let db = Db::new(pool, self.timeout, self.wait.unwrap_or(self.timeout), self.slow);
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
