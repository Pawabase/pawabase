//! Looks after the functions process: started when a function is first called, again when it dies,
//! and ended when nobody calls any more.

mod live;
pub mod start;

use std::os::unix::fs::DirBuilderExt;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use anyhow::{Context, Result};
use axum::http::HeaderMap;
use bytes::Bytes;
use kernel::crypto::word;
use tokio::time::timeout;

use crate::state::lock;
use crate::{process, wire};
use live::{Live, Lost, Running};
use start::Slot;

/// Why there is no answer from the function.
#[derive(Debug)]
pub enum Failure {
    Time,
    Busy,
    TooLarge,
    Crashed(String),
    NotStarted,
}
/// What the function answered.
pub struct Reply {
    pub status: u16,
    pub headers: HeaderMap,
    pub body: Bytes,
}
/// The functions process, whether there is one now or not.
pub struct Runtime {
    pub program: PathBuf,
    /// What every process is told; the word and the socket are made anew each time.
    pub settings: process::Settings,
    pub folder: PathBuf,
    pub idle: Duration,
    pub slot: Mutex<Slot>,
    pub count: AtomicU64,
}
impl Runtime {
    /// Makes the private folder for the sockets. Starts nothing yet.
    pub fn new(
        settings: &kernel::settings::Settings,
        program: PathBuf,
        idle: Duration,
    ) -> Result<Self> {
        // a socket's path has a largest length, so not in the data folder
        let folder = std::env::temp_dir().join(format!("pb-{}", word(9)));
        std::fs::DirBuilder::new()
            .mode(0o700)
            .create(&folder)
            .with_context(|| format!("making {}", folder.display()))?;
        let f = &settings.functions;
        let absolute = |path: PathBuf| std::path::absolute(&path).unwrap_or(path);
        let settings = process::Settings {
            socket: PathBuf::new(),
            core: folder.join("core"),
            word: String::new(),
            runner: absolute(f.runner.clone()),
            compiled: absolute(process::compiled(settings)),
            memory: f.memory,
            time_ms: f.time.as_millis() as u64,
            at_once: f.at_once,
            private_network: f.private_network,
            max_answer: 8 << 20,
        };
        Ok(Self {
            program,
            settings,
            folder,
            idle,
            slot: Mutex::default(),
            count: AtomicU64::new(0),
        })
    }
    /// Where the process asks Core for things.
    pub fn core(&self) -> PathBuf {
        self.settings.core.clone()
    }
    /// Whether a word is the one the process of now was given.
    pub fn knows(&self, word: &str) -> bool {
        self.live()
            .is_some_and(|live| kernel::crypto::same(&live.word, word))
    }
    /// The process of now, when there is one that lives.
    pub fn live(&self) -> Option<Arc<Live>> {
        lock(&self.slot)
            .now
            .as_ref()?
            .peek()?
            .clone()
            .filter(|live| !live.over.load(Ordering::Acquire))
    }
    /// The process's id and how many calls it runs, while there is one.
    pub fn state(&self) -> Option<(Option<u32>, usize)> {
        self.live()
            .map(|live| (live.pid, live.running.load(Ordering::Acquire)))
    }
    /// Runs one packed call. `patience`: how long to wait for the process to start.
    pub async fn run(
        self: &Arc<Self>,
        packed: Bytes,
        time: Duration,
        patience: Duration,
    ) -> Result<Reply, Failure> {
        match self.once(packed.clone(), time, patience).await {
            // it had died and we did not know yet: the call never reached it
            Err(Lost::Unreached) => self.once(packed, time, patience).await,
            other => other,
        }
        .map_err(|lost| match lost {
            Lost::Failed(failure) => failure,
            Lost::Unreached => Failure::NotStarted,
        })
    }
    /// Waits until there is a process to run calls in.
    pub async fn ready(self: &Arc<Self>, patience: Duration) -> bool {
        timeout(patience, self.start())
            .await
            .ok()
            .flatten()
            .is_some()
    }
    /// Sends a call once, and reads what came of it.
    pub async fn once(
        self: &Arc<Self>,
        packed: Bytes,
        time: Duration,
        patience: Duration,
    ) -> Result<Reply, Lost> {
        let started = self.start();
        let live = timeout(patience, started)
            .await
            .ok()
            .flatten()
            .ok_or(Failure::NotStarted)?;
        live.running.fetch_add(1, Ordering::AcqRel);
        let _running = Running(&live);
        // it waits for a place, then runs: either may take the whole time
        let reply = live
            .http
            .post("http://functions/run")
            .header(wire::WORD, &live.word)
            .header(wire::TIME, time.as_millis() as u64)
            .timeout(time * 2 + Duration::from_secs(3))
            .body(packed)
            .send()
            .await;
        let reply = match reply {
            Ok(reply) => reply,
            Err(error) => return Err(live.lost(&error).await),
        };
        let (status, headers) = (reply.status().as_u16(), reply.headers().clone());
        let body = match reply.bytes().await {
            Ok(body) => body,
            Err(error) => return Err(live.lost(&error).await),
        };
        match headers.get(wire::ENDED).map(|v| v.as_bytes()) {
            None if headers.contains_key(wire::LOGS) => Ok(Reply {
                status,
                headers,
                body,
            }),
            None => Err(Failure::Crashed("the function ended without an answer".into()).into()),
            Some(b"time") => Err(Failure::Time.into()),
            Some(b"busy") => Err(Failure::Busy.into()),
            Some(b"too_large") => Err(Failure::TooLarge.into()),
            Some(_) => Err(Failure::Crashed(String::from_utf8_lossy(&body).into_owned()).into()),
        }
    }
}

impl Drop for Runtime {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.folder);
    }
}
