//! Several changes that happen together or not at all.

use crate::{
    Engine, Error, Executor, Insert, Later, Record, Result, Sql, engine::Session, error,
    executor::queries, insert,
};
use parking_lot::Mutex as Quick;
use std::{
    sync::{
        Arc,
        atomic::{AtomicU32, Ordering},
    },
    time::Duration,
};
use tokio::sync::Mutex;

type Hook = Box<dyn FnOnce() + Send>;

/// A transaction. See [`Db::transaction`](crate::Db::transaction).
#[derive(Clone)]
pub struct Tx(Arc<Inner>);

struct Inner {
    engine: Engine,
    timeout: Duration,
    /// Empty when the transaction has ended.
    session: Mutex<Option<Box<dyn Session>>>,
    after: Quick<Vec<Hook>>,
    parts: AtomicU32,
}

queries!(Tx);

impl Tx {
    pub(crate) async fn begin(
        mut session: Box<dyn Session>,
        engine: Engine,
        timeout: Duration,
    ) -> Result<Self> {
        limited(timeout, session.begin()).await?;
        Ok(Self(Arc::new(Inner {
            engine,
            timeout,
            session: Mutex::new(Some(session)),
            after: Quick::default(),
            parts: AtomicU32::new(0),
        })))
    }

    /// Saves everything, or undoes it. Copies of the transaction are of no use after this.
    pub(crate) async fn end(self, commit: bool) -> Result {
        let mut session = self.0.session.lock().await.take().ok_or_else(ended)?;
        limited(self.0.timeout, session.end(commit)).await?;
        drop(session);
        if commit {
            for hook in std::mem::take(&mut *self.0.after.lock()) {
                hook();
            }
        }
        Ok(())
    }

    /// Saves everything. Only for a transaction from [`Db::begin`](crate::Db::begin):
    /// [`Db::transaction`](crate::Db::transaction) does this for you.
    pub async fn commit(self) -> Result {
        self.end(true).await
    }

    /// Undoes everything, and waits until that is done.
    pub async fn undo(self) -> Result {
        self.end(false).await
    }

    /// Runs something once everything is saved, and never when it is undone.
    pub fn after_commit(&self, hook: impl FnOnce() + Send + 'static) {
        self.0.after.lock().push(Box::new(hook));
    }

    /// A part that can fail without the rest: its changes are undone, and the transaction goes on.
    pub async fn part<T, F>(&self, work: F) -> Result<T>
    where
        F: AsyncFnOnce(Tx) -> Result<T>,
    {
        // A name of its own, because MySQL forgets the outer of two with the same name.
        let name = format!("ax1s_part_{}", self.0.parts.fetch_add(1, Ordering::Relaxed));
        self.script(&format!("savepoint {name}")).await?;
        match work(self.clone()).await {
            Ok(value) => {
                self.script(&format!("release savepoint {name}")).await?;
                Ok(value)
            }
            Err(error) => {
                self.script(&format!("rollback to savepoint {name}")).await?;
                Err(error)
            }
        }
    }

    /// Runs several statements, without values. There is no time limit.
    pub async fn script(&self, text: &str) -> Result {
        let mut session = self.0.session.lock().await;
        session.as_mut().ok_or_else(ended)?.script(text).await
    }

    /// Puts rows in a table, as many at once as the database takes.
    pub async fn insert<T: Insert>(&self, table: &str, rows: &[T]) -> Result<u64> {
        let mut changed = 0;
        for sql in insert::statements(table, rows, self.0.engine)? {
            changed += self.run(sql).await?;
        }
        Ok(changed)
    }

    /// Inserts one row and gives the id the database made. See
    /// [`Db::insert_id`](crate::Db::insert_id).
    pub async fn insert_id(&self, sql: Sql) -> Result<i64> {
        let mut session = self.0.session.lock().await;
        let done =
            limited(self.0.timeout, session.as_mut().ok_or_else(ended)?.execute(sql)).await?;
        done.id.ok_or_else(no_id)
    }
}

impl Executor for Tx {
    fn engine(&self) -> Engine {
        self.0.engine
    }

    fn fetch(&self, sql: Sql) -> Later<'_, Vec<Record>> {
        Box::pin(async move {
            let mut session = self.0.session.lock().await;
            limited(self.0.timeout, session.as_mut().ok_or_else(ended)?.fetch(sql)).await
        })
    }

    fn execute(&self, sql: Sql) -> Later<'_, u64> {
        Box::pin(async move {
            let mut session = self.0.session.lock().await;
            let work = session.as_mut().ok_or_else(ended)?.execute(sql);
            Ok(limited(self.0.timeout, work).await?.rows)
        })
    }

    fn script<'a>(&'a self, text: &'a str) -> Later<'a, ()> {
        Box::pin(Tx::script(self, text))
    }
}

fn ended() -> Error {
    Error::internal("This transaction has ended.")
}

pub(crate) fn no_id() -> Error {
    Error::internal(
        "The database made no id. In Postgres, use `returning id` with `.value(…)` instead.",
    )
}

pub(crate) async fn limited<T>(
    limit: Duration,
    work: impl Future<Output = Result<T>>,
) -> Result<T> {
    tokio::time::timeout(limit, work).await.unwrap_or_else(|_| Err(error::timeout()))
}
