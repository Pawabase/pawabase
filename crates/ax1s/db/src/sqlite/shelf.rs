//! Connections, handed out and put back.

use crate::{Result, error};
use parking_lot::Mutex;
use rusqlite::Connection;
use std::sync::Arc;
use tokio::sync::{OwnedSemaphorePermit, Semaphore};

type Open = dyn Fn() -> Result<Connection> + Send + Sync;

pub struct Shelf {
    idle: Arc<Mutex<Vec<Connection>>>,
    room: Arc<Semaphore>,
    open: Arc<Open>,
}

impl Shelf {
    pub fn new(most: usize, open: impl Fn() -> Result<Connection> + Send + Sync + 'static) -> Self {
        Self {
            idle: Arc::default(),
            room: Arc::new(Semaphore::new(most)),
            open: Arc::new(open),
        }
    }

    pub async fn take(&self) -> Result<Taken> {
        let permit = self.room.clone().acquire_owned().await.map_err(error::unreachable)?;
        let idle = self.idle.lock().pop();
        let connection = match idle {
            Some(connection) => connection,
            None => {
                let open = self.open.clone();
                tokio::task::spawn_blocking(move || open()).await??
            }
        };
        Ok(Taken { connection: Some(connection), idle: self.idle.clone(), _permit: permit })
    }
}

/// A connection in use. Wherever it is dropped, it goes back clean.
pub struct Taken {
    /// Empty only while it is dropped.
    connection: Option<Connection>,
    idle: Arc<Mutex<Vec<Connection>>>,
    _permit: OwnedSemaphorePermit,
}

impl Taken {
    pub fn get(&self) -> Option<&Connection> {
        self.connection.as_ref()
    }
}

impl Drop for Taken {
    fn drop(&mut self) {
        let Some(connection) = self.connection.take() else {
            return;
        };
        if !connection.is_autocommit() && connection.execute_batch("rollback").is_err() {
            return;
        }
        self.idle.lock().push(connection);
    }
}
