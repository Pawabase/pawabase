//! Opening a queue in a database: its options, and making the table.

use super::Database;
use crate::{
    Queue, Result,
    store::{KEEP_FAILED, Pending},
};
use ax1s_core::{Error, IntoDuration};
use ax1s_db::Db;
use std::{future::IntoFuture, time::Duration};

/// A queue in a database that is about to be opened. See [`Queue::db`].
#[must_use = "it is not opened until you `await` it"]
pub struct OpenDatabase {
    db: Db,
    table: String,
    poll: Duration,
    keep_failed: Duration,
}

impl OpenDatabase {
    pub(crate) fn new(db: Db) -> Self {
        let table = "ax1s_jobs".into();
        Self { db, table, poll: Duration::from_secs(1), keep_failed: KEEP_FAILED }
    }

    /// The table to keep jobs in: `ax1s_jobs` unless you say so. It can have a schema in front,
    /// which must be there.
    pub fn table(mut self, table: impl Into<String>) -> Self {
        self.table = table.into();
        self
    }

    /// How often an idle worker looks for jobs that other servers pushed. A second unless you say
    /// so. Jobs pushed through this queue, or a clone of it, wake it at once.
    pub fn poll(mut self, every: impl IntoDuration) -> Self {
        self.poll = every.into_duration().max(Duration::from_millis(1));
        self
    }

    /// Removes failed jobs after this long. 30 days unless you say so.
    pub fn keep_failed(mut self, time: impl IntoDuration) -> Self {
        self.keep_failed = time.into_duration();
        self
    }

    async fn open(self) -> Result<Queue> {
        check(&self.table)?;
        let database = Database::new(self.db, &self.table, self.poll, self.keep_failed);
        let (db, words) = (&database.db, &database.words);
        if db.run(words.check()).await.is_err() {
            // `if not exists` alone is not safe when two servers start at the same moment.
            let lock = db.lock(&format!("ax1s_queue {}", self.table)).await?;
            let made = db.script(&words.create()).await;
            lock.release().await?;
            made?;
        }
        Ok(Queue::new(database))
    }
}

/// The name becomes part of the SQL, so it may only have what needs no quotes.
fn check(table: &str) -> Result {
    let part = |part: &str| {
        part.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
            && part.chars().all(|c| c.is_ascii_alphanumeric() || c == '_')
    };
    if table.len() <= 50 && table.split('.').count() <= 2 && table.split('.').all(part) {
        return Ok(());
    }
    Err(Error::invalid(format!(
        "{table:?} cannot be the table of a queue. Use up to 50 letters, digits and \"_\"."
    )))
}

impl IntoFuture for OpenDatabase {
    type Output = Result<Queue>;
    type IntoFuture = Pending<'static, Queue>;

    fn into_future(self) -> Self::IntoFuture {
        Box::pin(self.open())
    }
}
