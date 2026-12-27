//! One connection to Postgres.

use super::{errors, read, tls::Tls};
use crate::{
    Engine, Later, Record, Result, Sql, Value,
    engine::{Done, Session},
};
use deadpool_postgres::Object;
use futures_util::{TryStreamExt, pin_mut};
use tokio::sync::mpsc;
use tokio_postgres::{Row, types::ToSql};

pub struct PgSession {
    /// Empty only while it is dropped.
    client: Option<Object>,
    tls: Tls,
    /// Something is going on, and it was not finished if this is dropped now.
    busy: bool,
    /// In a transaction: a statement that failed cannot be tried again.
    open: bool,
    /// Holds a lock, which only ends with the connection.
    kept: bool,
}

impl PgSession {
    pub fn new(client: Object, tls: Tls) -> Self {
        Self { client: Some(client), tls, busy: false, open: false, kept: false }
    }

    /// From now on this connection is closed when it is dropped.
    pub fn keep(&mut self) {
        self.kept = true;
    }

    /// From now on it goes back to the others when it is dropped.
    pub fn give_back(&mut self) {
        self.kept = false;
    }

    fn client(&self) -> Result<&Object> {
        self.client.as_ref().ok_or_else(|| crate::Error::internal("The connection is closed."))
    }

    /// Runs it with the statement that was kept for this text. When that no longer fits, because a
    /// table was changed, it is prepared again.
    async fn run(&mut self, sql: Sql, want: Want) -> Result<Answer> {
        let (text, values) = sql.render(Engine::Postgres)?;
        let values = references(&values);
        self.busy = true;
        let client = self.client()?;
        let mut result = once(client, &text, &values, want).await;
        if !self.open && result.as_ref().is_err_and(errors::stale) {
            client.statement_cache.clear();
            result = once(client, &text, &values, want).await;
        }
        self.busy = false;
        result.map_err(errors::query)
    }
}

#[derive(Clone, Copy)]
enum Want {
    Rows,
    Count,
}

struct Answer {
    rows: Vec<Row>,
    count: u64,
}

async fn once(
    client: &Object,
    text: &str,
    values: &[&(dyn ToSql + Sync)],
    want: Want,
) -> std::result::Result<Answer, tokio_postgres::Error> {
    let statement = client.prepare_cached(text).await?;
    Ok(match want {
        Want::Rows => Answer { rows: client.query(&statement, values).await?, count: 0 },
        Want::Count => Answer { rows: vec![], count: client.execute(&statement, values).await? },
    })
}

fn references(values: &[Value]) -> Vec<&(dyn ToSql + Sync)> {
    values.iter().map(|value| value as _).collect()
}

impl Session for PgSession {
    fn fetch(&mut self, sql: Sql) -> Later<'_, Vec<Record>> {
        Box::pin(async move {
            let rows = self.run(sql, Want::Rows).await?.rows;
            let Some(first) = rows.first() else {
                return Ok(Vec::new());
            };
            let names = read::names(first.columns());
            rows.iter().map(|row| read::record(row, &names)).collect()
        })
    }

    fn execute(&mut self, sql: Sql) -> Later<'_, Done> {
        Box::pin(async move {
            let rows = self.run(sql, Want::Count).await?.count;
            Ok(Done { rows, id: None })
        })
    }

    fn script<'a>(&'a mut self, text: &'a str) -> Later<'a, ()> {
        Box::pin(async move {
            self.busy = true;
            let result = self.client()?.batch_execute(text).await;
            self.busy = false;
            result.map_err(errors::query)
        })
    }

    fn stream(&mut self, sql: Sql, to: mpsc::Sender<Result<Record>>) -> Later<'_, ()> {
        Box::pin(async move {
            let (text, values) = sql.render(Engine::Postgres)?;
            self.busy = true;
            let client = self.client()?;
            let statement = client.prepare_cached(&text).await.map_err(errors::query)?;
            let rows = client.query_raw(&statement, &values).await.map_err(errors::query)?;
            let names = read::names(statement.columns());
            pin_mut!(rows);
            while let Some(row) = rows.try_next().await.map_err(errors::query)? {
                if to.send(read::record(&row, &names)).await.is_err() {
                    // Nobody is listening. Still busy, so the rest is cancelled.
                    return Ok(());
                }
            }
            self.busy = false;
            Ok(())
        })
    }

    fn begin(&mut self) -> Later<'_, ()> {
        Box::pin(async {
            self.open = true;
            self.script("begin").await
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

impl Drop for PgSession {
    /// A connection goes back to the others only when nothing is going on in it.
    fn drop(&mut self) {
        if !self.busy && !self.open && !self.kept {
            return;
        }
        let Some(client) = self.client.take() else {
            return;
        };
        let runtime = tokio::runtime::Handle::try_current();
        if self.busy || self.kept {
            let client = Object::take(client);
            if self.busy
                && let Ok(runtime) = runtime
            {
                // Otherwise the server would go on working for nobody.
                let (cancel, tls) = (client.cancel_token(), self.tls.clone());
                runtime.spawn(async move { cancel.cancel_query(tls).await });
            }
        } else if let Ok(runtime) = runtime {
            // A transaction nobody ended. It is undone, and the connection is as good as new.
            runtime.spawn(async move {
                if client.batch_execute("rollback").await.is_err() {
                    drop(Object::take(client));
                }
            });
        } else {
            drop(Object::take(client));
        }
    }
}
