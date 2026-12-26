//! What the service holds in memory: the functions it knows, the calls running now, and the ways
//! to everything else.

pub mod calls;
pub mod kept;
pub mod model;

use std::collections::{BTreeMap, HashMap};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use kernel::crypto::word;
use kernel::{App, Error, Result};
use serde_json::Value;
use tokio::sync::Notify;
use tokio::sync::broadcast::error::RecvError;

use crate::cache::Cache;
use crate::deploy::Builder;
use crate::history::Recorder;
use crate::runtime::Runtime;
use crate::state::kept::Kept;

pub use calls::{Call, OpenCall};
pub use model::{Access, Function, Listening, Named};

/// Code held in memory at most, in bytes.
const MOST_CODE: usize = 64 << 20;

/// Runs that may wait before no more are taken from outside. What events and schedules start is never refused.
pub const MOST_WAITING: i64 = 10_000;

/// News that a function changed.
pub const FUNCTIONS: &str = "functions:known";

/// News that a value changed.
pub const ENV: &str = "functions:env";

/// News that a trigger or a webhook's address changed.
pub const LISTENING: &str = "functions:listening";

/// The service's state, shared by every request and every background task.
pub struct Functions {
    pub runtime: Arc<Runtime>,
    pub cache: Cache,
    pub builder: Builder,
    pub history: Recorder,
    /// The latest webhook refused at each address: a flood of them is written down once a second.
    pub refused: Mutex<HashMap<String, Instant>>,
    pub calls: Mutex<HashMap<String, Arc<Call>>>,
    /// Jobs running here, to stop one.
    pub stops: Mutex<HashMap<String, Arc<Notify>>>,
    pub known: Mutex<HashMap<String, Arc<Function>>>,
    pub changes: AtomicU64,
    pub env: Kept<BTreeMap<String, String>>,
    pub listening: Kept<Listening>,
    pub waiting: Mutex<Option<(Instant, i64)>>,
}
impl Functions {
    pub fn new(runtime: Arc<Runtime>, builder: Builder, history: Recorder) -> Self {
        Self {
            runtime,
            builder,
            history,
            cache: Cache::default(),
            refused: Mutex::default(),
            calls: Mutex::default(),
            stops: Mutex::default(),
            known: Mutex::default(),
            changes: AtomicU64::new(0),
            env: Kept::default(),
            listening: Kept::default(),
            waiting: Mutex::default(),
        }
    }
    /// Begins a call: gives it a word that works until what comes back is dropped.
    pub fn open(&self, call: Call) -> OpenCall<'_> {
        let word = word(24);
        lock(&self.calls).insert(word.clone(), Arc::new(call));
        OpenCall {
            calls: &self.calls,
            word,
        }
    }
    /// The running call a word belongs to.
    pub fn call(&self, word: &str) -> Result<Arc<Call>> {
        lock(&self.calls)
            .get(word)
            .cloned()
            .ok_or_else(|| Error::unauthorized("This call is over.").code("call_over"))
    }

    /// A function as it runs now, from memory when it is there.
    pub async fn find(&self, app: &App, name: &str) -> Result<Arc<Function>> {
        if let Some(found) = lock(&self.known).get(name) {
            return Ok(found.clone());
        }
        let changes = self.changes.load(Ordering::Acquire);
        let client = app.db().await?;
        let sql = client
            .prepare_cached(
                "SELECT f.access, f.admin, f.sql, f.timeout, f.version, \
             v.code FROM fn.functions f JOIN fn.versions v ON v.function = f.name AND \
             v.version = f.version WHERE f.name = $1",
            )
            .await?;
        let row = client
            .query_opt(&sql, &[&name])
            .await?
            .ok_or_else(|| missing(name))?;
        let access = serde_json::from_value(row.get::<_, Value>(0)).map_err(Error::internal)?;
        let function = Arc::new(Function {
            name: name.into(),
            access,
            admin: row.get(1),
            sql: row.get(2),
            timeout: Duration::from_secs(row.get::<_, i32>(3).max(1) as u64),
            version: row.get(4),
            code: row.get(5),
        });
        let mut known = lock(&self.known);
        if self.changes.load(Ordering::Acquire) == changes {
            if known.values().map(|f| f.code.len() + 1000).sum::<usize>() + function.code.len()
                > MOST_CODE
            {
                known.clear();
            }
            known.insert(name.into(), function.clone());
        }
        Ok(function)
    }
    /// The project's values, with ours: what functions find in `env`.
    pub async fn env(&self, app: &App) -> Result<Arc<BTreeMap<String, String>>> {
        self.env
            .get(async {
                let client = app.db().await?;
                let mut env = BTreeMap::new();
                for row in client.query("SELECT name, sealed FROM fn.env", &[]).await? {
                    let (name, sealed): (String, Vec<u8>) = (row.get(0), row.get(1));
                    match app.seal.open(&format!("value {name}"), &sealed) {
                        Ok(value) => {
                            env.insert(name, String::from_utf8_lossy(&value).into_owned());
                        }
                        Err(error) => {
                            tracing::error!(name, %error, "a value for functions cannot be read")
                        }
                    }
                }
                let key: Option<String> = client
                    .query_opt(
                        "SELECT shown FROM pb.api_keys WHERE kind = 'publishable' \
             AND revoked_at IS NULL ORDER BY created_at LIMIT 1",
                        &[],
                    )
                    .await?
                    .map(|r| r.get(0));
                env.insert("PAWABASE_URL".into(), app.settings.public_url.clone());
                env.insert("PAWABASE_PROJECT".into(), "project".into()); // the client wants one; a server has only this one
                env.insert("PAWABASE_KEY".into(), key.unwrap_or_default());
                Ok(env)
            })
            .await
    }
    /// Which functions and addresses wait for which events.
    pub async fn listening(&self, app: &App) -> Result<Arc<Listening>> {
        self.listening
            .get(async {
                let client = app.db().await?;
                let triggers = client
                    .query(
                        "SELECT function, event FROM fn.triggers WHERE kind = \
             'event' AND enabled ORDER BY id",
                        &[],
                    )
                    .await?
                    .iter()
                    .map(|r| (r.get(0), r.get(1)))
                    .collect();
                let endpoints = client
                    .query(
                        "SELECT id, events FROM fn.endpoints WHERE enabled ORDER BY id",
                        &[],
                    )
                    .await?
                    .iter()
                    .map(|r| (r.get(0), r.get(1)))
                    .collect();
                Ok(Listening {
                    triggers,
                    endpoints,
                })
            })
            .await
    }
    /// Refuses when too much waits already. Counted once a second at most: with this many it is not free.
    pub async fn room(&self, app: &App) -> Result<()> {
        let known = lock(&self.waiting).filter(|(at, _)| at.elapsed() < Duration::from_secs(1));
        let waiting = match known {
            Some((_, waiting)) => waiting,
            None => {
                let waiting = app
                    .db()
                    .await?
                    .query_one(
                        "SELECT count(*) FROM (SELECT 1 FROM pb.jobs WHERE state = \
             'waiting' AND kind = 'function' LIMIT $1) w",
                        &[&MOST_WAITING],
                    )
                    .await?
                    .get(0);
                *lock(&self.waiting) = Some((Instant::now(), waiting));
                waiting
            }
        };
        if waiting < MOST_WAITING {
            return Ok(());
        }
        Err(Error::too_many(
            format!("{MOST_WAITING} runs are waiting already. Try again later."),
            60,
        )
        .code("queue_full"))
    }

    /// Drops what some news is about. No word means everything.
    pub fn forget(&self, word: &str) {
        let all = word.is_empty();
        if all || word == FUNCTIONS {
            self.changes.fetch_add(1, Ordering::AcqRel);
            lock(&self.known).clear();
        }
        if all || word == ENV {
            self.env.forget();
        }
        if all || word == LISTENING {
            self.listening.forget();
        }
    }
    /// Something was changed: here it counts at once, on other servers in a moment.
    pub async fn changed(&self, app: &App, word: &str) -> Result<()> {
        self.forget(word);
        app.tell(word).await
    }
    /// Listens for changes made on other servers, for as long as this one runs.
    pub async fn hear(self: Arc<Self>, app: Arc<App>) {
        let mut news = app.news.subscribe();
        loop {
            match news.recv().await {
                Ok(word) => self.forget(&word),
                Err(RecvError::Lagged(_)) => self.forget(""),
                Err(RecvError::Closed) => return,
            }
        }
    }
}

/// The state, or an error when functions are turned off.
pub fn of(app: &App) -> Result<Arc<Functions>> {
    app.shared()
        .ok_or_else(|| Error::unavailable("Functions are turned off."))
}
/// Locks, whatever became of whoever held it last.
pub fn lock<T>(held: &Mutex<T>) -> MutexGuard<'_, T> {
    held.lock().unwrap_or_else(|e| e.into_inner())
}
/// The error for a function that is not there.
pub fn missing(name: &str) -> Error {
    Error::not_found(format!("There is no function called \"{name}\".")).code("no_function")
}
