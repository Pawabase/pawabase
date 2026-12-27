//! The database itself.

use crate::{
    Engine, Error, Executor, Insert, Later, Lock, Options, Record, Result, Row, Rows, Sql, Tx,
    engine::{Done, Pool, Session, Use},
    executor::queries,
    insert,
    tx::{limited, no_id},
};
use std::{
    fmt,
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::sync::mpsc;

/// A database, and its connections. Copies share them, so clone it freely.
#[derive(Clone)]
pub struct Db {
    pool: Arc<dyn Pool>,
    timeout: Duration,
    /// How long to wait for a free connection.
    wait: Duration,
    slow: Option<Duration>,
}

queries!(Db);

impl Db {
    /// Connects to `postgres://…`, `mysql://…`, `sqlite:file.db` or `sqlite::memory:`.
    pub async fn connect(url: impl Into<String>) -> Result<Self> {
        Options::new(url).connect().await
    }

    /// Connects with settings of your own.
    pub fn options(url: impl Into<String>) -> Options {
        Options::new(url)
    }

    pub(crate) fn new(
        pool: Arc<dyn Pool>,
        timeout: Duration,
        wait: Duration,
        slow: Option<Duration>,
    ) -> Self {
        Self { pool, timeout, wait, slow }
    }

    /// Which database it is.
    pub fn engine(&self) -> Engine {
        self.pool.engine()
    }

    /// Asks the database for a sign of life.
    pub async fn check(&self) -> Result {
        self.value::<i64>(Sql::raw("select 1")).await.map(drop)
    }

    /// Saves everything the function does, or nothing if it gives an error.
    ///
    /// ```no_run
    /// # use ax1s_db::{Db, Result, sql};
    /// # async fn example(db: Db, from: i64, to: i64, amount: i64) -> Result {
    /// db.transaction(async |tx| {
    ///     tx.run(sql!("update accounts set balance = balance - {amount} where id = {from}")).await?;
    ///     tx.run(sql!("update accounts set balance = balance + {amount} where id = {to}")).await?;
    ///     Ok(())
    /// })
    /// .await?;
    /// # Ok(()) }
    /// ```
    ///
    /// Use `tx` for everything inside. SQLite has one writer, so writing with `db` in there waits
    /// for the transaction, which waits for you.
    pub async fn transaction<T, F>(&self, work: F) -> Result<T>
    where
        F: AsyncFnOnce(Tx) -> Result<T>,
    {
        let session = self.session(Use::Write).await?;
        let tx = Tx::begin(session, self.engine(), self.timeout).await?;
        match work(tx.clone()).await {
            Ok(value) => {
                tx.end(true).await?;
                Ok(value)
            }
            Err(error) => {
                if let Err(undo) = tx.end(false).await {
                    tracing::warn!("a transaction was not undone cleanly: {undo:?}");
                }
                Err(error)
            }
        }
    }

    /// Begins a transaction that you end yourself, with [`Tx::commit`]. Dropped before that, it is
    /// undone.
    ///
    /// ```no_run
    /// # use ax1s_db::{Db, Result, sql};
    /// # async fn example(db: Db, id: i64) -> Result {
    /// let tx = db.begin().await?;
    /// if tx.run(sql!("update seats set taken = true where id = {id} and not taken")).await? == 1 {
    ///     tx.commit().await?;
    /// }
    /// # Ok(()) }
    /// ```
    pub async fn begin(&self) -> Result<Tx> {
        Tx::begin(self.session(Use::Write).await?, self.engine(), self.timeout).await
    }

    /// Listens to a channel of Postgres's `notify`, on a connection of its own.
    ///
    /// ```no_run
    /// # async fn example(db: ax1s_db::Db) -> ax1s_db::Result {
    /// loop {
    ///     let mut news = db.listen("orders").await?;
    ///     // What was said while nobody listened is lost: read everything again here.
    ///     while let Ok(word) = news.next().await {
    ///         println!("{word}");
    ///     }
    /// }
    /// # }
    /// ```
    #[cfg(feature = "postgres")]
    pub async fn listen(&self, channel: &str) -> Result<crate::Listener> {
        self.pool.listen(channel).await
    }

    /// A connection as `tokio_postgres` has it, for what only Postgres can do. It goes back to the
    /// others when it is dropped.
    #[cfg(feature = "postgres")]
    pub async fn postgres(&self) -> Result<crate::postgres::Connection> {
        self.pool.postgres().await
    }

    /// Puts rows in a table, as many at once as the database takes. All of them or none.
    pub async fn insert<T: Insert>(&self, table: &str, rows: &[T]) -> Result<u64> {
        let mut statements = insert::statements(table, rows, self.engine())?;
        match statements.len() {
            0 => Ok(0),
            1 => self.run(statements.remove(0)).await,
            _ => {
                self.transaction(async |tx| {
                    let mut changed = 0;
                    for sql in statements {
                        changed += tx.run(sql).await?;
                    }
                    Ok(changed)
                })
                .await
            }
        }
    }

    /// Inserts one row and gives the id the database made, in MySQL and SQLite. In Postgres (and
    /// SQLite) you can also write `returning id` and use [`Db::value`].
    pub async fn insert_id(&self, sql: Sql) -> Result<i64> {
        self.done(sql).await?.id.ok_or_else(no_id)
    }

    /// Rows one at a time, never all in memory. The time limit is for the first row only.
    pub fn stream<T: Row>(&self, sql: Sql) -> Rows<T> {
        let (to, from) = mpsc::channel(64);
        let db = self.clone();
        tokio::spawn(async move {
            let work = async {
                let mut session = db.session(purpose(&sql)).await?;
                session.stream(sql, to.clone()).await
            };
            if let Err(error) = work.await {
                let _ = to.send(Err(error)).await;
            }
        });
        Rows::new(from)
    }

    /// Runs several statements, without values. There is no time limit.
    pub async fn script(&self, text: &str) -> Result {
        self.session(Use::Write).await?.script(text).await
    }

    /// Waits for a lock that every server using this database can see. It keeps one connection
    /// busy while you hold it.
    pub async fn lock(&self, name: &str) -> Result<Lock> {
        let mut wait = Duration::from_millis(10);
        loop {
            if let Some(lock) = self.try_lock(name).await? {
                return Ok(lock);
            }
            tokio::time::sleep(wait).await;
            wait = (wait * 2).min(Duration::from_millis(250));
        }
    }

    /// Takes the lock if nobody has it.
    pub async fn try_lock(&self, name: &str) -> Result<Option<Lock>> {
        Ok(limited(self.timeout, self.pool.try_lock(name)).await?.map(Lock))
    }

    async fn session(&self, purpose: Use) -> Result<Box<dyn Session>> {
        match tokio::time::timeout(self.wait, self.pool.session(purpose)).await {
            Ok(session) => session,
            Err(_) => {
                Err(Error::unavailable("No connection to the database came free in time.")
                    .code("busy"))
            }
        }
    }

    async fn done(&self, sql: Sql) -> Result<Done> {
        self.timed(sql, async |sql| {
            let mut session = self.session(Use::Write).await?;
            limited(self.timeout, session.execute(sql)).await
        })
        .await
    }

    /// Runs it, and logs the text when it was slow.
    async fn timed<T>(&self, sql: Sql, work: impl AsyncFnOnce(Sql) -> Result<T>) -> Result<T> {
        let Some(limit) = self.slow else {
            return work(sql).await;
        };
        let text = sql.as_str().to_owned();
        let start = Instant::now();
        let result = work(sql).await;
        let took = start.elapsed();
        if took > limit {
            tracing::warn!(ms = took.as_millis() as u64, sql = text, "slow query");
        }
        result
    }
}

impl Executor for Db {
    fn engine(&self) -> Engine {
        self.pool.engine()
    }

    fn fetch(&self, sql: Sql) -> Later<'_, Vec<Record>> {
        Box::pin(self.timed(sql, async |sql| {
            let mut session = self.session(purpose(&sql)).await?;
            limited(self.timeout, session.fetch(sql)).await
        }))
    }

    fn execute(&self, sql: Sql) -> Later<'_, u64> {
        Box::pin(async move { Ok(self.done(sql).await?.rows) })
    }

    fn script<'a>(&'a self, text: &'a str) -> Later<'a, ()> {
        Box::pin(Db::script(self, text))
    }
}

impl fmt::Debug for Db {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Db({:?})", self.engine())
    }
}

/// Whether it only reads. Only SQLite cares, and there a wrong "yes" is refused by the database.
#[cfg_attr(not(feature = "sqlite"), allow(unused_variables))]
fn purpose(sql: &Sql) -> Use {
    #[cfg(feature = "sqlite")]
    if matches!(sql.first_word().as_str(), "select" | "values" | "explain") {
        return Use::Read;
    }
    Use::Write
}
