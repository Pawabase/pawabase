//! The places to test, and small helpers.
#![allow(dead_code)]

use ax1s_queue::{Id, Job, Queue, Result, store::Taken, store::Wanted};
use serde::{Deserialize, Serialize};
use std::{future::Future, time::Duration};

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, Job)]
#[job(retries = 2)]
pub struct Number(pub u32);

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, Job)]
#[job(name = "letter/v1", queue = "post", retries = 0, timeout = "20s")]
pub struct Letter {
    pub text: String,
}

/// A queue of its own for one test, and how to clean up after it.
pub struct Place {
    pub queue: Queue,
    #[cfg(feature = "db")]
    pub db: Option<(ax1s_db::Db, String)>,
    folder: Option<std::path::PathBuf>,
    prefix: Option<String>,
}

pub fn name() -> String {
    format!("q_{}", Id::new()).to_lowercase()
}

#[cfg(any(feature = "redis", feature = "postgres", feature = "mysql"))]
fn address(variable: &str, default: &str) -> String {
    std::env::var(variable).unwrap_or_else(|_| default.into())
}

pub async fn memory() -> Place {
    Place {
        queue: Queue::memory(),
        #[cfg(feature = "db")]
        db: None,
        folder: None,
        prefix: None,
    }
}

#[cfg(feature = "redis")]
pub async fn redis() -> Place {
    let url = address("AX1S_REDIS", "redis://127.0.0.1:15502");
    let prefix = name();
    let queue = Queue::redis(url).prefix(&prefix).await.expect("Redis for the tests");
    Place {
        queue,
        #[cfg(feature = "db")]
        db: None,
        folder: None,
        prefix: Some(prefix),
    }
}

#[cfg(feature = "db")]
async fn database(url: &str, folder: Option<std::path::PathBuf>) -> Place {
    let db = ax1s_db::Db::options(url).connections(4).connect().await.expect("a database");
    let table = name();
    let queue = Queue::db(&db).table(&table).poll("10s").await.expect("a queue");
    Place { queue, db: Some((db, table)), folder, prefix: None }
}

#[cfg(feature = "postgres")]
pub async fn postgres() -> Place {
    database(&address("AX1S_POSTGRES", "postgres://postgres@127.0.0.1:15501/ax1s"), None).await
}

#[cfg(feature = "mysql")]
pub async fn mysql() -> Place {
    database(&address("AX1S_MYSQL", "mysql://root@127.0.0.1:15503/ax1s"), None).await
}

#[cfg(feature = "sqlite")]
pub async fn sqlite() -> Place {
    // A folder of its own, because the database keeps more files beside the first.
    let folder = std::env::temp_dir().join(name());
    std::fs::create_dir(&folder).expect("a folder for the test");
    database(&format!("sqlite://{}/jobs.db", folder.display()), Some(folder)).await
}

impl Place {
    /// The same jobs, as another server sees them.
    #[cfg(any(feature = "redis", feature = "db"))]
    pub async fn other(&self) -> Result<Queue> {
        #[cfg(feature = "db")]
        if let Some((db, table)) = &self.db {
            return Queue::db(db).table(table).poll("100ms").await;
        }
        #[cfg(feature = "redis")]
        if let Some(prefix) = &self.prefix {
            let url = address("AX1S_REDIS", "redis://127.0.0.1:15502");
            return Queue::redis(url).prefix(prefix).await;
        }
        panic!("these jobs are in memory");
    }

    pub async fn clean(self) -> Result {
        self.queue.clear().await?;
        #[cfg(feature = "db")]
        if let Some((db, table)) = self.db {
            db.script(&format!("drop table {table}")).await?;
        }
        if let Some(folder) = self.folder {
            std::fs::remove_dir_all(folder)?;
        }
        Ok(())
    }
}

/// Takes like a worker that then does nothing with it.
pub async fn take(queue: &Queue, names: &[&str], limit: usize, lease: u64) -> Result<Vec<Taken>> {
    let names: Vec<String> = names.iter().map(ToString::to_string).collect();
    let queues = ["default".to_string(), "post".to_string()];
    let lease = Duration::from_millis(lease);
    let wanted = Wanted { queues: &queues, names: &names, limit, lease };
    Ok(queue.store().take(wanted).await?.jobs)
}

pub async fn sleep(millis: u64) {
    tokio::time::sleep(Duration::from_millis(millis)).await;
}

/// Waits until this is so, for ten seconds at most.
pub async fn until<F: Future<Output = bool>>(what: &str, check: impl Fn() -> F) {
    for _ in 0..1000 {
        if check().await {
            return;
        }
        sleep(10).await;
    }
    panic!("it never came to this: {what}");
}
