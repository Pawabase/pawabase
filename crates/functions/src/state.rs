//! What the part holds in memory: the functions it knows, the calls running now, and the ways to everything else.

use std::{collections::{BTreeMap, HashMap}, sync::{Arc, Mutex, MutexGuard, atomic::{AtomicU64, Ordering}}, time::{Duration, Instant}};
use kernel::{App, Caller, Error, Result, crypto::word};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use tokio::sync::{Notify, broadcast::error::RecvError};
use crate::{cache::Cache, deploy::Builder, history::Recorder, runtime::Runtime};

/// Who may call a function.
#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(untagged)]
pub enum Access { Named(Named), Roles(Vec<String>) }
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Named { Public, Key, SignedIn }

/// A function as it runs now.
#[derive(Debug)]
pub struct Function { pub name: String, pub access: Access, pub admin: bool, pub sql: bool, pub timeout: Duration, pub version: i32, pub code: String }

/// One running call, and what it may do. Its word stops working when it is over.
pub struct Call { pub function: String, pub caller: Option<Caller>, pub admin: bool, pub sql: bool, pub depth: i32, pub ip: String, pub agent: Option<String> }
impl Call {
    pub fn actor(&self) -> String { self.caller.as_ref().map_or_else(|| format!("function:{}", self.function), |c| c.email.clone().unwrap_or_else(|| c.id.clone())) }
}
pub struct Open<'a> { calls: &'a Mutex<HashMap<String, Arc<Call>>>, pub word: String }
impl Drop for Open<'_> { fn drop(&mut self) { lock(self.calls).remove(&self.word); } }

/// What waits for events, looked at for every one of them.
#[derive(Debug, Default)]
pub struct Listening { pub triggers: Vec<(String, String)>, pub endpoints: Vec<(String, Vec<String>)> }

/// Something read from the database and kept until it changes.
struct Kept<T> { value: Mutex<Option<(Instant, Arc<T>)>>, changes: AtomicU64 }
impl<T> Default for Kept<T> { fn default() -> Self { Self { value: Mutex::default(), changes: AtomicU64::new(0) } } }
impl<T> Kept<T> {
    fn forget(&self) { self.changes.fetch_add(1, Ordering::AcqRel); *lock(&self.value) = None; }
    async fn get(&self, read: impl Future<Output = Result<T>>) -> Result<Arc<T>> {
        // read again now and then, should news of a change ever be missed
        if let Some((at, value)) = &*lock(&self.value) && at.elapsed() < Duration::from_secs(60) { return Ok(value.clone()); }
        let changes = self.changes.load(Ordering::Acquire);
        let value = Arc::new(read.await?);
        let mut held = lock(&self.value);
        if self.changes.load(Ordering::Acquire) == changes { *held = Some((Instant::now(), value.clone())); }
        Ok(value)
    }
}

pub struct Functions {
    pub runtime: Arc<Runtime>, pub cache: Cache, pub builder: Builder, pub history: Recorder,
    /// The latest webhook refused at each address: a flood of them is written down once a second.
    pub refused: Mutex<HashMap<String, Instant>>,
    calls: Mutex<HashMap<String, Arc<Call>>>,
    /// Jobs running here, to stop one.
    pub stops: Mutex<HashMap<String, Arc<Notify>>>,
    known: Mutex<HashMap<String, Arc<Function>>>, changes: AtomicU64,
    env: Kept<BTreeMap<String, String>>, listening: Kept<Listening>, waiting: Mutex<Option<(Instant, i64)>>,
}
/// Code held in memory at most, in bytes.
const MOST_CODE: usize = 64 << 20;
/// Runs that may wait before no more are taken from outside. What events and schedules start is never refused.
pub const MOST_WAITING: i64 = 10_000;
pub const FUNCTIONS: &str = "functions:known";
pub const ENV: &str = "functions:env";
pub const LISTENING: &str = "functions:listening";

pub fn lock<T>(held: &Mutex<T>) -> MutexGuard<'_, T> { held.lock().unwrap_or_else(|e| e.into_inner()) }
pub fn of(app: &App) -> Result<Arc<Functions>> { app.shared().ok_or_else(|| Error::unavailable("Functions are turned off.")) }

impl Functions {
    pub fn new(runtime: Arc<Runtime>, builder: Builder, history: Recorder) -> Self {
        Self { runtime, builder, history, cache: Cache::default(), refused: Mutex::default(), calls: Mutex::default(), stops: Mutex::default(), known: Mutex::default(), changes: AtomicU64::new(0), env: Kept::default(), listening: Kept::default(), waiting: Mutex::default() }
    }
    pub fn open(&self, call: Call) -> Open<'_> {
        let word = word(24);
        lock(&self.calls).insert(word.clone(), Arc::new(call));
        Open { calls: &self.calls, word }
    }
    pub fn call(&self, word: &str) -> Result<Arc<Call>> { lock(&self.calls).get(word).cloned().ok_or_else(|| Error::unauthorized("This call is over.").code("call_over")) }

    pub async fn find(&self, app: &App, name: &str) -> Result<Arc<Function>> {
        if let Some(found) = lock(&self.known).get(name) { return Ok(found.clone()); }
        let changes = self.changes.load(Ordering::Acquire);
        let client = app.db().await?;
        let sql = client.prepare_cached("SELECT f.access, f.admin, f.sql, f.timeout, f.version, v.code FROM fn.functions f JOIN fn.versions v ON v.function = f.name AND v.version = f.version WHERE f.name = $1").await?;
        let row = client.query_opt(&sql, &[&name]).await?.ok_or_else(|| missing(name))?;
        let access = serde_json::from_value(row.get::<_, Value>(0)).map_err(Error::internal)?;
        let function = Arc::new(Function { name: name.into(), access, admin: row.get(1), sql: row.get(2), timeout: Duration::from_secs(row.get::<_, i32>(3).max(1) as u64), version: row.get(4), code: row.get(5) });
        let mut known = lock(&self.known);
        if self.changes.load(Ordering::Acquire) == changes {
            if known.values().map(|f| f.code.len() + 1000).sum::<usize>() + function.code.len() > MOST_CODE { known.clear(); }
            known.insert(name.into(), function.clone());
        }
        Ok(function)
    }
    /// The project's values, with ours: what functions find in `env`.
    pub async fn env(&self, app: &App) -> Result<Arc<BTreeMap<String, String>>> {
        self.env.get(async {
            let client = app.db().await?;
            let mut env = BTreeMap::new();
            for row in client.query("SELECT name, sealed FROM fn.env", &[]).await? {
                let (name, sealed): (String, Vec<u8>) = (row.get(0), row.get(1));
                match app.seal.open(&format!("value {name}"), &sealed) {
                    Ok(value) => { env.insert(name, String::from_utf8_lossy(&value).into_owned()); }
                    Err(error) => tracing::error!(name, %error, "a value for functions cannot be read"),
                }
            }
            let key: Option<String> = client.query_opt("SELECT shown FROM pb.api_keys WHERE kind = 'publishable' AND revoked_at IS NULL ORDER BY created_at LIMIT 1", &[]).await?.map(|r| r.get(0));
            env.insert("PAWABASE_URL".into(), app.settings.public_url.clone());
            env.insert("PAWABASE_PROJECT".into(), "project".into()); // the client wants one; a server has only this one
            env.insert("PAWABASE_KEY".into(), key.unwrap_or_default());
            Ok(env)
        }).await
    }
    pub async fn listening(&self, app: &App) -> Result<Arc<Listening>> {
        self.listening.get(async {
            let client = app.db().await?;
            let triggers = client.query("SELECT function, event FROM fn.triggers WHERE kind = 'event' AND enabled ORDER BY id", &[]).await?.iter().map(|r| (r.get(0), r.get(1))).collect();
            let endpoints = client.query("SELECT id, events FROM fn.endpoints WHERE enabled ORDER BY id", &[]).await?.iter().map(|r| (r.get(0), r.get(1))).collect();
            Ok(Listening { triggers, endpoints })
        }).await
    }
    /// Refuses when too much waits already. Counted once a second at most: with this many it is not free.
    pub async fn room(&self, app: &App) -> Result<()> {
        let known = lock(&self.waiting).filter(|(at, _)| at.elapsed() < Duration::from_secs(1));
        let waiting = match known {
            Some((_, waiting)) => waiting,
            None => {
                let waiting = app.db().await?.query_one("SELECT count(*) FROM (SELECT 1 FROM pb.jobs WHERE state = 'waiting' AND kind = 'function' LIMIT $1) w", &[&MOST_WAITING]).await?.get(0);
                *lock(&self.waiting) = Some((Instant::now(), waiting));
                waiting
            }
        };
        if waiting < MOST_WAITING { return Ok(()); }
        Err(Error::too_many(format!("{MOST_WAITING} runs are waiting already. Try again later."), 60).code("queue_full"))
    }

    fn forget(&self, word: &str) {
        let all = word.is_empty();
        if all || word == FUNCTIONS { self.changes.fetch_add(1, Ordering::AcqRel); lock(&self.known).clear(); }
        if all || word == ENV { self.env.forget(); }
        if all || word == LISTENING { self.listening.forget(); }
    }
    /// Something was changed: here it counts at once, on other servers in a moment.
    pub async fn changed(&self, app: &App, word: &str) -> Result<()> { self.forget(word); app.tell(word).await }
    pub async fn hear(self: Arc<Self>, app: Arc<App>) {
        let mut news = app.news.subscribe();
        loop { match news.recv().await { Ok(word) => self.forget(&word), Err(RecvError::Lagged(_)) => self.forget(""), Err(RecvError::Closed) => return } }
    }
}
pub fn missing(name: &str) -> Error { Error::not_found(format!("There is no function called \"{name}\".")).code("no_function") }
