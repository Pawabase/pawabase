//! What every database has to be able to do. One implementation for each of them.

use crate::{Error, Later, Record, Result, Sql};
use tokio::sync::mpsc;

/// Which database it is.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
#[non_exhaustive]
pub enum Engine {
    /// `postgres://…`
    Postgres,
    /// `mysql://…`, version 8 or newer
    MySql,
    /// `sqlite:…`
    Sqlite,
}

/// What a connection is wanted for. Only SQLite tells them apart: it has one writer.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Use {
    #[cfg_attr(not(feature = "sqlite"), allow(dead_code))]
    Read,
    Write,
}

/// Connections, kept and handed out.
pub(crate) trait Pool: Send + Sync {
    fn engine(&self) -> Engine;

    fn session(&self, purpose: Use) -> Later<'_, Box<dyn Session>>;

    /// Listens to a channel, on a connection of its own.
    #[cfg(feature = "postgres")]
    fn listen<'a>(&'a self, _channel: &'a str) -> Later<'a, crate::Listener> {
        Box::pin(async { Err(only_postgres()) })
    }

    /// A connection as the library below has it.
    #[cfg(feature = "postgres")]
    fn postgres(&self) -> Later<'_, crate::postgres::Connection> {
        Box::pin(async { Err(only_postgres()) })
    }

    /// Takes a named lock, if it is free. It is let go when what comes back is dropped.
    fn try_lock<'a>(&'a self, name: &'a str) -> Later<'a, Option<Box<dyn Held>>>;
}

/// One connection. Dropped in the middle of something, it does not go back to the others.
pub(crate) trait Session: Send {
    fn fetch(&mut self, sql: Sql) -> Later<'_, Vec<Record>>;
    fn execute(&mut self, sql: Sql) -> Later<'_, Done>;
    fn script<'a>(&'a mut self, text: &'a str) -> Later<'a, ()>;
    /// Sends rows until there are no more, or nobody is listening.
    fn stream(&mut self, sql: Sql, to: mpsc::Sender<Result<Record>>) -> Later<'_, ()>;
    fn begin(&mut self) -> Later<'_, ()>;
    fn end(&mut self, commit: bool) -> Later<'_, ()>;
}

/// What a statement did.
#[derive(Debug, Clone, Copy, Default)]
pub(crate) struct Done {
    pub rows: u64,
    pub id: Option<i64>,
}

/// A lock that is held.
pub(crate) trait Held: Send + Sync {
    fn release(self: Box<Self>) -> Later<'static, ()>;
}

#[cfg(feature = "postgres")]
fn only_postgres() -> Error {
    Error::invalid("Only Postgres can do this.")
}

/// The engine of an address, or an error that says what is possible.
pub(crate) fn of(url: &str) -> Result<Engine> {
    match url.split(':').next().unwrap_or_default() {
        "postgres" | "postgresql" => Ok(Engine::Postgres),
        "mysql" | "mariadb" => Ok(Engine::MySql),
        "sqlite" => Ok(Engine::Sqlite),
        // The address may hold a password, so it is not repeated.
        _ => Err(Error::invalid(
            "A database address starts with postgres://, mysql:// or sqlite:, such as sqlite:shop.db.",
        )),
    }
}
