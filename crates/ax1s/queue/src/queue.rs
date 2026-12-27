//! The queue: a handle to where the jobs are.

use crate::{Counts, Entry, Id, Job, Memory, Push, PushMany, Result, Store, store::Pending};
use std::{fmt, future::IntoFuture, sync::Arc};

/// Where jobs are pushed. Clones are cheap and are the same queue.
///
/// ```
/// # use ax1s_queue::{Job, Queue, Result};
/// # #[derive(serde::Serialize, serde::Deserialize, Job)]
/// # struct Resize { path: String }
/// # #[tokio::main]
/// # async fn main() -> Result {
/// let queue = Queue::memory();
/// let job = queue.push(Resize { path: "cat.png".into() }).unique("cat.png").urgent().await?;
/// assert!(!job.duplicate);
/// assert_eq!(queue.counts().await?.ready, 1);
/// # Ok(())
/// # }
/// ```
#[derive(Clone)]
pub struct Queue {
    pub(crate) store: Arc<dyn Store>,
}

impl fmt::Debug for Queue {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Queue")
    }
}

impl Queue {
    /// A queue kept in a store of your own, or in one with other settings.
    pub fn new(store: impl Store) -> Self {
        Self { store: Arc::new(store) }
    }

    /// Jobs in the memory of this program. They are gone when it ends.
    pub fn memory() -> Self {
        Self::new(Memory::new())
    }

    /// Jobs in Redis, shared by every server that uses the same address and prefix.
    ///
    /// ```no_run
    /// # async fn example() -> ax1s_queue::Result {
    /// use ax1s_queue::Queue;
    /// let queue = Queue::redis("redis://127.0.0.1").await?;
    /// let other = Queue::redis("redis://127.0.0.1").prefix("shop").keep_failed("7d").await?;
    /// # Ok(())
    /// # }
    /// ```
    #[cfg(feature = "redis")]
    pub fn redis(url: impl Into<String>) -> crate::OpenRedis {
        crate::OpenRedis::new(url.into())
    }

    /// Jobs in a table of your database: Postgres, MySQL or SQLite. The table is made when it is
    /// not there.
    ///
    /// ```no_run
    /// # async fn example() -> ax1s_queue::Result {
    /// use ax1s_db::Db;
    /// use ax1s_queue::Queue;
    /// let db = Db::connect("postgres://localhost/shop").await?;
    /// let queue = Queue::db(&db).await?;
    /// let other = Queue::db(&db).table("mail_jobs").poll("250ms").await?;
    /// # Ok(())
    /// # }
    /// ```
    #[cfg(feature = "db")]
    pub fn db(db: &ax1s_db::Db) -> crate::OpenDatabase {
        crate::OpenDatabase::new(db.clone())
    }

    /// Jobs where the address says: `memory:`, `redis://`, `postgres://`, `mysql://` or `sqlite:`.
    ///
    /// ```
    /// # #[tokio::main]
    /// # async fn main() -> ax1s_queue::Result {
    /// let queue = ax1s_queue::Queue::open("memory:").await?;
    /// # Ok(())
    /// # }
    /// ```
    pub async fn open(url: &str) -> Result<Self> {
        match url.split(':').next().unwrap_or_default() {
            "memory" => Ok(Self::memory()),
            #[cfg(feature = "redis")]
            "redis" | "rediss" | "redis-cluster" | "rediss-cluster" | "unix" | "redis+unix" => {
                Self::redis(url).await
            }
            #[cfg(feature = "db")]
            "postgres" | "postgresql" | "mysql" | "sqlite" => {
                Self::db(&ax1s_db::Db::connect(url).await?).await
            }
            // The rest of the address may hold a password.
            scheme => Err(crate::Error::invalid(format!(
                "There is no queue for \"{scheme}:\". Is the feature for it switched on?"
            ))),
        }
    }

    /// The place behind this queue, for tools that need more than the queue offers.
    pub fn store(&self) -> &dyn Store {
        &*self.store
    }

    /// Puts a job in the queue. Say how, if you like, and `await` it.
    pub fn push<J: Job>(&self, job: J) -> Push<'_> {
        Push::new(self, &job)
    }

    /// Puts many jobs in the queue at once, which is much faster than one by one.
    ///
    /// ```
    /// # use ax1s_queue::{Job, Queue, Result};
    /// # #[derive(serde::Serialize, serde::Deserialize, Job)]
    /// # struct Count(u32);
    /// # #[tokio::main]
    /// # async fn main() -> Result {
    /// let queue = Queue::memory();
    /// let ids = queue.push_many((1..=1000).map(Count)).delay("5s").await?;
    /// assert_eq!(ids.len(), 1000);
    /// # Ok(())
    /// # }
    /// ```
    pub fn push_many<J: Job>(&self, jobs: impl IntoIterator<Item = J>) -> PushMany<'_> {
        PushMany::new(self, jobs)
    }

    /// Looks at one job. A job that is done is no longer there.
    pub async fn find(&self, id: &Id) -> Result<Option<Entry>> {
        self.store.find(*id).await
    }

    /// The jobs that failed for good, the newest first, 100 at a time.
    ///
    /// ```
    /// # #[tokio::main]
    /// # async fn main() -> ax1s_queue::Result {
    /// # let queue = ax1s_queue::Queue::memory();
    /// let page = queue.failed().limit(20).await?;
    /// if let Some(last) = page.last() {
    ///     let next = queue.failed().limit(20).before(&last.id).await?;
    /// }
    /// # Ok(())
    /// # }
    /// ```
    pub fn failed(&self) -> Failed<'_> {
        Failed { queue: self, before: None, limit: 100 }
    }

    /// Runs a failed job again, with all its tries. False when it is not among the failed.
    /// It no longer holds its unique key.
    pub async fn replay(&self, id: &Id) -> Result<bool> {
        self.store.replay(*id).await
    }

    /// Runs every failed job again, and says how many.
    pub async fn replay_all(&self) -> Result<u64> {
        self.store.replay_all().await
    }

    /// Removes a failed job. False when it is not among the failed.
    pub async fn forget(&self, id: &Id) -> Result<bool> {
        self.store.forget(*id).await
    }

    /// Removes a job that is not done yet. False when there is none.
    ///
    /// When it is running, its worker notices within a third of its lease and stops it.
    pub async fn cancel(&self, id: &Id) -> Result<bool> {
        self.store.cancel(*id).await
    }

    /// How many jobs there are.
    pub async fn counts(&self) -> Result<Counts> {
        self.store.counts().await
    }

    /// Removes every job, also those that run or have failed, and says how many.
    pub async fn clear(&self) -> Result<u64> {
        self.store.clear().await
    }
}

/// Failed jobs, page by page. See [`Queue::failed`].
#[derive(Debug, Clone, Copy)]
#[must_use = "it does nothing until you `await` it"]
pub struct Failed<'a> {
    queue: &'a Queue,
    before: Option<Id>,
    limit: usize,
}

impl Failed<'_> {
    /// At most this many, up to 1000.
    pub fn limit(mut self, limit: usize) -> Self {
        self.limit = limit.clamp(1, 1000);
        self
    }

    /// Only those pushed before this one: give the last id of the page before.
    pub fn before(mut self, id: &Id) -> Self {
        self.before = Some(*id);
        self
    }
}

impl<'a> IntoFuture for Failed<'a> {
    type Output = Result<Vec<Entry>>;
    type IntoFuture = Pending<'a, Vec<Entry>>;

    fn into_future(self) -> Self::IntoFuture {
        self.queue.store.failed(self.before, self.limit)
    }
}
