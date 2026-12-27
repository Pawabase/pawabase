//! One connection to SQLite.

use super::{errors, shelf::Taken};
use crate::{
    Engine, Error, Later, Record, Result, Sql, Value,
    engine::{Done, Session},
    value::time_text,
};
use rusqlite::{Connection, InterruptHandle, Statement, types::Value as Lite};
use std::sync::Arc;
use tokio::sync::mpsc;

pub struct LiteSession {
    /// Away while a thread works with it.
    connection: Option<Taken>,
    /// Stops what is running, when this is dropped before it ended.
    running: Option<InterruptHandle>,
}

impl LiteSession {
    pub fn new(connection: Taken) -> Self {
        Self { connection: Some(connection), running: None }
    }

    /// Lends the connection to a thread that may wait.
    async fn work<T: Send + 'static>(
        &mut self,
        work: impl FnOnce(&Connection) -> Result<T> + Send + 'static,
    ) -> Result<T> {
        let gone = || Error::internal("The connection is closed.");
        let taken = self.connection.take().ok_or_else(gone)?;
        self.running = Some(taken.get().ok_or_else(gone)?.get_interrupt_handle());
        let (taken, result) = tokio::task::spawn_blocking(move || {
            let result = taken.get().ok_or_else(gone).and_then(work);
            (taken, result)
        })
        .await?;
        self.running = None;
        self.connection = Some(taken);
        result
    }

    async fn plain(&mut self, text: &'static str) -> Result {
        self.work(move |connection| connection.execute_batch(text).map_err(errors::query)).await
    }
}

impl Drop for LiteSession {
    fn drop(&mut self) {
        if let Some(running) = &self.running {
            running.interrupt();
        }
    }
}

impl Session for LiteSession {
    fn fetch(&mut self, sql: Sql) -> Later<'_, Vec<Record>> {
        Box::pin(self.work(move |connection| {
            let mut records = Vec::new();
            each(connection, sql, |record| {
                records.push(record);
                true
            })?;
            Ok(records)
        }))
    }

    fn execute(&mut self, sql: Sql) -> Later<'_, Done> {
        Box::pin(self.work(move |connection| {
            let before = connection.total_changes();
            each(connection, sql, |_| true)?;
            // `changes()` still holds the number of an earlier statement if this one changed nothing.
            let changed = connection.total_changes() != before;
            let rows = if changed { connection.changes() } else { 0 };
            Ok(Done { rows, id: changed.then(|| connection.last_insert_rowid()) })
        }))
    }

    fn script<'a>(&'a mut self, text: &'a str) -> Later<'a, ()> {
        let text = text.to_owned();
        Box::pin(
            self.work(move |connection| connection.execute_batch(&text).map_err(errors::query)),
        )
    }

    fn stream(&mut self, sql: Sql, to: mpsc::Sender<Result<Record>>) -> Later<'_, ()> {
        Box::pin(self.work(move |connection| {
            each(connection, sql, |record| to.blocking_send(Ok(record)).is_ok())
        }))
    }

    fn begin(&mut self) -> Later<'_, ()> {
        // Takes the right to write at once. Later it could be refused halfway.
        Box::pin(self.plain("begin immediate"))
    }

    fn end(&mut self, commit: bool) -> Later<'_, ()> {
        Box::pin(self.plain(if commit { "commit" } else { "rollback" }))
    }
}

/// Runs a query and gives each row to `row`, until that says to stop.
fn each(connection: &Connection, sql: Sql, mut row: impl FnMut(Record) -> bool) -> Result {
    let (text, values) = sql.render(Engine::Sqlite)?;
    let mut statement = connection.prepare_cached(&text).map_err(errors::query)?;
    let names: Arc<[String]> = statement.column_names().map(str::to_owned).collect();
    bind(&mut statement, values)?;
    let mut rows = statement.raw_query();
    while let Some(found) = rows.next().map_err(errors::query)? {
        let values = (0..names.len())
            .map(|i| found.get::<_, Lite>(i).map(read).map_err(errors::query))
            .collect::<Result<_>>()?;
        if !row(Record::new(names.clone(), values)) {
            break;
        }
    }
    Ok(())
}

fn bind(statement: &mut Statement<'_>, values: Vec<Value>) -> Result {
    if statement.parameter_count() != values.len() {
        return Err(Error::internal("The query has a `?` of its own. Write values as `{value}`."));
    }
    for (i, value) in values.into_iter().enumerate() {
        statement.raw_bind_parameter(i + 1, write(value)).map_err(errors::query)?;
    }
    Ok(())
}

fn write(value: Value) -> Lite {
    match value {
        Value::Null | Value::Wrong(_) => Lite::Null,
        Value::Bool(b) => Lite::Integer(b.into()),
        Value::Int(n) => Lite::Integer(n),
        Value::Float(n) => Lite::Real(n),
        Value::Text(text) => Lite::Text(text),
        Value::Bytes(bytes) => Lite::Blob(bytes),
        Value::Json(json) => Lite::Text(json.to_string()),
        Value::Time(time) => Lite::Text(time_text(time)),
        Value::Uuid(id) => Lite::Text(id.to_string()),
        array @ Value::Array(_) => Lite::Text(array.into_json().to_string()),
    }
}

fn read(value: Lite) -> Value {
    match value {
        Lite::Null => Value::Null,
        Lite::Integer(n) => Value::Int(n),
        Lite::Real(n) => Value::Float(n),
        Lite::Text(text) => Value::Text(text),
        Lite::Blob(bytes) => Value::Bytes(bytes),
    }
}
