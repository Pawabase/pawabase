//! One connection to MySQL.

use super::{errors, values};
use crate::{
    Engine, Error, Later, Record, Result, Sql,
    engine::{Done, Session},
};
use mysql_async::{Conn, Params, Pool, prelude::Queryable};
use tokio::sync::mpsc;

pub struct MySession {
    /// Empty only while it is dropped.
    connection: Option<Conn>,
    pool: Pool,
    /// Something is going on, and it was not finished if this is dropped now.
    busy: bool,
    /// In a transaction or holding a lock: not to be shared.
    open: bool,
}

impl MySession {
    pub fn new(connection: Conn, pool: Pool) -> Self {
        Self { connection: Some(connection), pool, busy: false, open: false }
    }

    /// Whether this connection is closed when it is dropped, instead of going back to the others.
    pub fn keep(&mut self, keep: bool) {
        self.open = keep;
    }

    fn start(&mut self) -> Result<&mut Conn> {
        self.busy = true;
        self.connection.as_mut().ok_or_else(|| Error::internal("The connection is closed."))
    }
}

fn parts(sql: Sql) -> Result<(String, Params)> {
    let (text, values) = sql.render(Engine::MySql)?;
    let values: Vec<_> = values.into_iter().map(values::write).collect();
    Ok((text, if values.is_empty() { Params::Empty } else { Params::Positional(values) }))
}

impl Session for MySession {
    fn fetch(&mut self, sql: Sql) -> Later<'_, Vec<Record>> {
        Box::pin(async move {
            let (text, params) = parts(sql)?;
            let rows = self.start()?.exec::<mysql_async::Row, _, _>(text, params).await;
            self.busy = false;
            let rows = rows.map_err(errors::query)?;
            let Some(first) = rows.first() else {
                return Ok(Vec::new());
            };
            let names = values::names(first.columns_ref());
            Ok(rows.into_iter().map(|row| values::record(row, &names)).collect())
        })
    }

    fn execute(&mut self, sql: Sql) -> Later<'_, Done> {
        Box::pin(async move {
            let (text, params) = parts(sql)?;
            let connection = self.start()?;
            let result = connection.exec_drop(text, params).await;
            let done = Done {
                rows: connection.affected_rows(),
                id: connection.last_insert_id().and_then(|id| i64::try_from(id).ok()),
            };
            self.busy = false;
            result.map(|()| done).map_err(errors::query)
        })
    }

    fn script<'a>(&'a mut self, text: &'a str) -> Later<'a, ()> {
        Box::pin(async move {
            let result = self.start()?.query_drop(text).await;
            self.busy = false;
            result.map_err(errors::query)
        })
    }

    fn stream(&mut self, sql: Sql, to: mpsc::Sender<Result<Record>>) -> Later<'_, ()> {
        Box::pin(async move {
            let (text, params) = parts(sql)?;
            let mut rows = self.start()?.exec_iter(text, params).await.map_err(errors::query)?;
            let names = values::names(rows.columns_ref());
            while let Some(row) = rows.next().await.map_err(errors::query)? {
                if to.send(Ok(values::record(row, &names))).await.is_err() {
                    // Nobody is listening. Still busy, so the rest is cancelled.
                    return Ok(());
                }
            }
            drop(rows);
            self.busy = false;
            Ok(())
        })
    }

    fn begin(&mut self) -> Later<'_, ()> {
        Box::pin(async {
            self.open = true;
            self.script("start transaction").await
        })
    }

    fn end(&mut self, commit: bool) -> Later<'_, ()> {
        Box::pin(async move {
            self.script(if commit { "commit" } else { "rollback" }).await?;
            self.open = false;
            Ok(())
        })
    }
}

impl Drop for MySession {
    /// A connection in the middle of something is closed instead of given back, and MySQL is asked
    /// to stop.
    fn drop(&mut self) {
        if !self.busy && !self.open {
            return;
        }
        let Some(connection) = self.connection.take() else {
            return;
        };
        let (id, busy, pool) = (connection.id(), self.busy, self.pool.clone());
        if let Ok(runtime) = tokio::runtime::Handle::try_current() {
            runtime.spawn(async move {
                let _ = connection.disconnect().await;
                if busy && let Ok(mut other) = pool.get_conn().await {
                    let _ = other.query_drop(format!("kill {id}")).await;
                }
            });
        }
    }
}
