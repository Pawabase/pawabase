//! SQLite: one connection that writes, and several that read.
//!
//! SQLite works in the thread that calls it, so each piece of work goes to a thread that may wait.

mod errors;
mod lock;
mod session;
mod shelf;

use crate::{
    Engine, Error, Later, Options, Result,
    engine::{Held, Pool, Session, Use},
};
use ax1s_core::OrError;
use lock::Locks;
use rusqlite::{Connection, OpenFlags};
use session::LiteSession;
use shelf::Shelf;
use std::{path::PathBuf, sync::Arc, time::Duration};

struct LitePool {
    writer: Shelf,
    /// Empty for a database in memory: there, everything uses the one connection.
    readers: Option<Shelf>,
    locks: Locks,
}

pub(crate) async fn connect(options: &Options) -> Result<Arc<dyn Pool>> {
    let address = options.url.trim_start_matches("sqlite:");
    let address = address.strip_prefix("//").unwrap_or(address);
    if address.is_empty() {
        return Err(Error::invalid("Name a file, as in sqlite:shop.db, or use sqlite::memory:."));
    }
    let timeout = options.timeout;
    if address == ":memory:" {
        let open = move || open(None, false, timeout);
        let writer = Shelf::new(1, open);
        return Ok(Arc::new(LitePool { writer, readers: None, locks: Locks::memory() }));
    }

    let path = PathBuf::from(address);
    let writer = {
        let path = path.clone();
        Shelf::new(1, move || open(Some(&path), false, timeout))
    };
    // The writer makes the file, so it goes first.
    drop(writer.take().await?);
    let readers = {
        let path = path.clone();
        Shelf::new(options.connections, move || open(Some(&path), true, timeout))
    };
    Ok(Arc::new(LitePool { writer, readers: Some(readers), locks: Locks::file(path) }))
}

fn open(path: Option<&PathBuf>, only_read: bool, timeout: Duration) -> Result<Connection> {
    let connection = match path {
        Some(path) => Connection::open_with_flags(path, OpenFlags::default()),
        None => Connection::open_in_memory(),
    }
    .or_unavailable("The SQLite file cannot be opened.")?;
    connection.busy_timeout(timeout.min(Duration::from_secs(3600))).map_err(errors::query)?;
    connection.set_prepared_statement_cache_capacity(256);
    // Readers do not wait for the writer, and a crash loses at most the last changes of a power cut.
    let settings = "pragma journal_mode = wal; pragma synchronous = normal; \
                    pragma foreign_keys = on; pragma temp_store = memory;";
    connection.execute_batch(settings).map_err(errors::query)?;
    if only_read {
        connection.execute_batch("pragma query_only = on;").map_err(errors::query)?;
    }
    Ok(connection)
}

impl Pool for LitePool {
    fn engine(&self) -> Engine {
        Engine::Sqlite
    }

    fn session(&self, purpose: Use) -> Later<'_, Box<dyn Session>> {
        Box::pin(async move {
            let shelf = match (&self.readers, purpose) {
                (Some(readers), Use::Read) => readers,
                _ => &self.writer,
            };
            Ok(Box::new(LiteSession::new(shelf.take().await?)) as Box<dyn Session>)
        })
    }

    fn try_lock<'a>(&'a self, name: &'a str) -> Later<'a, Option<Box<dyn Held>>> {
        Box::pin(async move { self.locks.take(name) })
    }
}
