//! Looks after the functions process: started when a function is first called, again when it dies, and ended when nobody calls any more.

use std::{os::unix::fs::DirBuilderExt, path::PathBuf, process::Stdio, sync::{Arc, Mutex, MutexGuard, atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering}}, time::{Duration, Instant}};
use anyhow::{Context, Result, bail};
use bytes::Bytes;
use futures::{FutureExt, future::{BoxFuture, Shared}};
use http::HeaderMap;
use kernel::crypto::word;
use tokio::{io::{AsyncBufReadExt, AsyncWriteExt, BufReader}, process::{Child, Command}, time::{sleep, timeout}};
use crate::{process, wire};

/// Making the runner ready for a new machine takes this long at worst.
const START: Duration = Duration::from_secs(180);
const LONGEST_WAIT: Duration = Duration::from_secs(30);
/// A process that lived this long was not broken from the start.
const WELL: Duration = Duration::from_secs(60);

#[derive(Debug)]
pub enum Failure { Time, Busy, TooLarge, Crashed(String), NotStarted }

pub struct Reply { pub status: u16, pub headers: HeaderMap, pub body: Bytes }

pub struct Runtime {
    program: PathBuf,
    /// What every process is told; the word and the socket are made anew each time.
    settings: process::Settings,
    folder: PathBuf,
    idle: Duration,
    slot: Mutex<Slot>,
    count: AtomicU64,
}
#[derive(Default)]
struct Slot { now: Option<Start>, failures: u32, not_before: Option<Instant> }
type Start = Shared<BoxFuture<'static, Option<Arc<Live>>>>;

/// One process.
struct Live { http: reqwest::Client, word: String, running: AtomicUsize, used: Mutex<Instant>, over: AtomicBool, pid: Option<u32> }
enum Lost { /// Nothing of the call was run, so it may be sent again.
    Unreached, Failed(Failure) }
impl From<Failure> for Lost { fn from(failure: Failure) -> Self { Self::Failed(failure) } }
impl Live {
    /// The line to it broke. When it died, that is known a moment later: until then, the next call would be sent to it too.
    async fn lost(&self, error: &reqwest::Error) -> Lost {
        for _ in 0..100 { if self.over.load(Ordering::Acquire) { break; } sleep(Duration::from_millis(10)).await; }
        if error.is_connect() { Lost::Unreached } else { Failure::Crashed("the functions process ended while it ran".into()).into() }
    }
}
struct Running<'a>(&'a Live);
impl Drop for Running<'_> { fn drop(&mut self) { self.0.running.fetch_sub(1, Ordering::AcqRel); *lock(&self.0.used) = Instant::now(); } }

fn lock<T>(held: &Mutex<T>) -> MutexGuard<'_, T> { held.lock().unwrap_or_else(|e| e.into_inner()) }

impl Runtime {
    pub fn new(settings: &kernel::settings::Settings, program: PathBuf, idle: Duration) -> Result<Self> {
        // a socket's path has a largest length, so not in the data folder
        let folder = std::env::temp_dir().join(format!("pb-{}", word(9)));
        std::fs::DirBuilder::new().mode(0o700).create(&folder).with_context(|| format!("making {}", folder.display()))?;
        let f = &settings.functions;
        let absolute = |path: PathBuf| std::path::absolute(&path).unwrap_or(path);
        let settings = process::Settings {
            socket: PathBuf::new(), core: folder.join("core"), word: String::new(), runner: absolute(f.runner.clone()), compiled: absolute(process::compiled(settings)),
            memory: f.memory, time_ms: f.time.as_millis() as u64, at_once: f.at_once, private_network: f.private_network, max_answer: 8 << 20,
        };
        Ok(Self { program, settings, folder, idle, slot: Mutex::default(), count: AtomicU64::new(0) })
    }
    /// Where the process asks Core for things.
    pub fn core(&self) -> PathBuf { self.settings.core.clone() }
    /// Whether a word is the one the process of now was given.
    pub fn knows(&self, word: &str) -> bool { self.live().is_some_and(|live| kernel::crypto::same(&live.word, word)) }
    fn live(&self) -> Option<Arc<Live>> { lock(&self.slot).now.as_ref()?.peek()?.clone().filter(|live| !live.over.load(Ordering::Acquire)) }
    /// The process's id and how many calls it runs, while there is one.
    pub fn state(&self) -> Option<(Option<u32>, usize)> { self.live().map(|live| (live.pid, live.running.load(Ordering::Acquire))) }

    /// Runs one packed call. `patience`: how long to wait for the process to start.
    pub async fn run(self: &Arc<Self>, packed: Bytes, time: Duration, patience: Duration) -> Result<Reply, Failure> {
        match self.once(packed.clone(), time, patience).await {
            // it had died and we did not know yet: the call never reached it
            Err(Lost::Unreached) => self.once(packed, time, patience).await,
            other => other,
        }.map_err(|lost| match lost { Lost::Failed(failure) => failure, Lost::Unreached => Failure::NotStarted })
    }
    /// Waits until there is a process to run calls in.
    pub async fn ready(self: &Arc<Self>, patience: Duration) -> bool { timeout(patience, self.start()).await.ok().flatten().is_some() }

    async fn once(self: &Arc<Self>, packed: Bytes, time: Duration, patience: Duration) -> Result<Reply, Lost> {
        let started = self.start();
        let live = timeout(patience, started).await.ok().flatten().ok_or(Failure::NotStarted)?;
        live.running.fetch_add(1, Ordering::AcqRel);
        let _running = Running(&live);
        // it waits for a place, then runs: either may take the whole time
        let reply = live.http.post("http://functions/run").header(wire::WORD, &live.word).header(wire::TIME, time.as_millis() as u64).timeout(time * 2 + Duration::from_secs(3)).body(packed).send().await;
        let reply = match reply { Ok(reply) => reply, Err(error) => return Err(live.lost(&error).await) };
        let (status, headers) = (reply.status().as_u16(), reply.headers().clone());
        let body = match reply.bytes().await { Ok(body) => body, Err(error) => return Err(live.lost(&error).await) };
        match headers.get(wire::ENDED).map(|v| v.as_bytes()) {
            None if headers.contains_key(wire::LOGS) => Ok(Reply { status, headers, body }),
            None => Err(Failure::Crashed("the function ended without an answer".into()).into()),
            Some(b"time") => Err(Failure::Time.into()),
            Some(b"busy") => Err(Failure::Busy.into()),
            Some(b"too_large") => Err(Failure::TooLarge.into()),
            Some(_) => Err(Failure::Crashed(String::from_utf8_lossy(&body).into_owned()).into()),
        }
    }

    /// The process of now, or a new one. Starting goes on when whoever asked stops waiting.
    fn start(self: &Arc<Self>) -> Start {
        let mut slot = lock(&self.slot);
        if let Some(now) = &slot.now {
            match now.peek() {
                None => return now.clone(),
                Some(Some(live)) if !live.over.load(Ordering::Acquire) => { *lock(&live.used) = Instant::now(); return now.clone(); }
                Some(_) => {}
            }
        }
        let (runtime, not_before) = (self.clone(), slot.not_before);
        let task = tokio::spawn(async move {
            if let Some(at) = not_before { tokio::time::sleep_until(at.into()).await; }
            match runtime.launch().await {
                Ok(live) => Some(live),
                Err(error) => { tracing::error!(error = %format!("{error:#}"), "the functions process could not be started"); runtime.failed(&mut lock(&runtime.slot)); None }
            }
        });
        let now: Start = async move { task.await.ok().flatten() }.boxed().shared();
        slot.now = Some(now.clone());
        now
    }
    fn failed(&self, slot: &mut Slot) {
        slot.failures += 1;
        slot.not_before = Some(Instant::now() + (Duration::from_millis(125) * 2u32.saturating_pow(slot.failures.min(10))).min(LONGEST_WAIT));
    }

    async fn launch(self: &Arc<Self>) -> Result<Arc<Live>> {
        let socket = self.folder.join(format!("run-{}", self.count.fetch_add(1, Ordering::Relaxed)));
        let settings = process::Settings { socket: socket.clone(), word: word(24), ..self.settings.clone() };
        let mut command = Command::new(&self.program);
        // nothing of our environment: the database's address and the project's secret are in it
        command.arg("functions").env_clear().envs(std::env::vars().filter(|(name, _)| matches!(name.as_str(), "RUST_LOG" | "RUST_BACKTRACE" | "TZ")))
            .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::inherit()).kill_on_drop(true);
        let mut child = command.spawn().with_context(|| format!("starting {}", self.program.display()))?;
        let (mut input, output) = (child.stdin.take().context("no input")?, child.stdout.take().context("no output")?);
        input.write_all((serde_json::to_string(&settings)? + "\n").as_bytes()).await?;
        let mut lines = BufReader::new(output).lines();
        if timeout(START, lines.next_line()).await.context("it took too long to start")??.as_deref() != Some("ready") { bail!("it ended while starting: {:?}", child.wait().await?); }
        tokio::spawn(async move { while let Ok(Some(line)) = lines.next_line().await { tracing::info!(target: "functions", "{line}"); } });
        let live = Arc::new(Live {
            http: reqwest::Client::builder().unix_socket(socket).no_proxy().build()?, word: settings.word, running: AtomicUsize::new(0), used: Mutex::new(Instant::now()), over: AtomicBool::new(false), pid: child.id(),
        });
        tracing::info!(pid = child.id(), "the functions process started");
        tokio::spawn(self.clone().watch(live.clone(), child, input));
        Ok(live)
    }
    /// Until the process ends, by itself or because it has nothing to do. `_input` is its line to us: it ends when that is closed.
    async fn watch(self: Arc<Self>, live: Arc<Live>, mut child: Child, input: tokio::process::ChildStdin) {
        let started = Instant::now();
        let look = (self.idle / 10).clamp(Duration::from_millis(50), Duration::from_secs(30));
        loop {
            tokio::select! {
                ended = child.wait() => {
                    live.over.store(true, Ordering::Release);
                    tracing::error!(?ended, "the functions process died");
                    let mut slot = lock(&self.slot);
                    if started.elapsed() > WELL { slot.failures = 0; }
                    self.failed(&mut slot);
                    return;
                }
                () = sleep(look) => {
                    let slot = lock(&self.slot);
                    // whoever takes it from the slot marks it used while holding the slot
                    if live.running.load(Ordering::Acquire) > 0 || lock(&live.used).elapsed() < self.idle { continue; }
                    live.over.store(true, Ordering::Release);
                    drop(slot);
                    break;
                }
            }
        }
        drop(input);
        if timeout(Duration::from_secs(5), child.wait()).await.is_err() { let _ = child.kill().await; }
        tracing::info!("the functions process was ended: nothing to do");
    }
}
impl Drop for Runtime { fn drop(&mut self) { let _ = std::fs::remove_dir_all(&self.folder); } }
