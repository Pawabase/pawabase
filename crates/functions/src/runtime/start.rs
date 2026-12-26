//! Starting the functions process, watching it, and ending it.

use std::process::Stdio;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use anyhow::{Context, Result, bail};
use futures::FutureExt;
use futures::future::{BoxFuture, Shared};
use kernel::crypto::word;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::{Child, Command};
use tokio::time::{sleep, timeout};

use super::{Runtime, live::Live};
use crate::process;
use crate::state::lock;

/// Making the runner ready for a new machine takes this long at worst.
pub const START: Duration = Duration::from_secs(180);

/// The longest wait before starting one again after it died.
const LONGEST_WAIT: Duration = Duration::from_secs(30);

/// A process that lived this long was not broken from the start.
const WELL: Duration = Duration::from_secs(60);

/// The process of now, how often it died since it last lived well, and when one may start again.
#[derive(Default)]
pub struct Slot {
    pub now: Option<Start>,
    pub failures: u32,
    pub not_before: Option<Instant>,
}
/// A process that starts, or has: everyone who waits for it waits for the same one.
type Start = Shared<BoxFuture<'static, Option<Arc<Live>>>>;

impl Runtime {
    /// The process of now, or a new one. Starting goes on when whoever asked stops waiting.
    pub(super) fn start(self: &Arc<Self>) -> Start {
        let mut slot = lock(&self.slot);
        if let Some(now) = &slot.now {
            match now.peek() {
                None => return now.clone(),
                Some(Some(live)) if !live.over.load(Ordering::Acquire) => {
                    *lock(&live.used) = Instant::now();
                    return now.clone();
                }
                Some(_) => {}
            }
        }
        let (runtime, not_before) = (self.clone(), slot.not_before);
        let task = tokio::spawn(async move {
            if let Some(at) = not_before {
                tokio::time::sleep_until(at.into()).await;
            }
            match runtime.launch().await {
                Ok(live) => Some(live),
                Err(error) => {
                    tracing::error!(error = %format!("{error:#}"), "the functions process could not be started");
                    runtime.failed(&mut lock(&runtime.slot));
                    None
                }
            }
        });
        let now: Start = async move { task.await.ok().flatten() }.boxed().shared();
        slot.now = Some(now.clone());
        now
    }
    /// Notes that one died, so the next waits longer: up to half a minute.
    fn failed(&self, slot: &mut Slot) {
        slot.failures += 1;
        slot.not_before = Some(
            Instant::now()
                + (Duration::from_millis(125) * 2u32.saturating_pow(slot.failures.min(10)))
                    .min(LONGEST_WAIT),
        );
    }
    /// Starts the program, tells it its settings, and waits until it says "ready".
    async fn launch(self: &Arc<Self>) -> Result<Arc<Live>> {
        let socket = self.folder.join(format!(
            "run-{}",
            self.count.fetch_add(1, Ordering::Relaxed)
        ));
        let settings = process::Settings {
            socket: socket.clone(),
            word: word(24),
            ..self.settings.clone()
        };
        let mut command = Command::new(&self.program);
        // nothing of our environment: the database's address and the project's secret are in it
        command
            .arg("functions")
            .env_clear()
            .envs(
                std::env::vars().filter(|(name, _)| {
                    matches!(name.as_str(), "RUST_LOG" | "RUST_BACKTRACE" | "TZ")
                }),
            )
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .kill_on_drop(true);
        let mut child = command
            .spawn()
            .with_context(|| format!("starting {}", self.program.display()))?;
        let (mut input, output) = (
            child.stdin.take().context("no input")?,
            child.stdout.take().context("no output")?,
        );
        input
            .write_all((serde_json::to_string(&settings)? + "\n").as_bytes())
            .await?;
        let mut lines = BufReader::new(output).lines();
        if timeout(START, lines.next_line())
            .await
            .context("it took too long to start")??
            .as_deref()
            != Some("ready")
        {
            bail!("it ended while starting: {:?}", child.wait().await?);
        }
        tokio::spawn(async move {
            while let Ok(Some(line)) = lines.next_line().await {
                tracing::info!(target: "functions", "{line}");
            }
        });
        let live = Arc::new(Live {
            http: reqwest::Client::builder()
                .unix_socket(socket)
                .no_proxy()
                .build()?,
            word: settings.word,
            running: AtomicUsize::new(0),
            used: Mutex::new(Instant::now()),
            over: AtomicBool::new(false),
            pid: child.id(),
        });
        tracing::info!(pid = child.id(), "the functions process started");
        tokio::spawn(self.clone().watch(live.clone(), child, input));
        Ok(live)
    }
    /// Until the process ends, by itself or because it has nothing to do. `_input` is its line to us: it ends when that is closed.
    async fn watch(
        self: Arc<Self>,
        live: Arc<Live>,
        mut child: Child,
        input: tokio::process::ChildStdin,
    ) {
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
        if timeout(Duration::from_secs(5), child.wait()).await.is_err() {
            let _ = child.kill().await;
        }
        tracing::info!("the functions process was ended: nothing to do");
    }
}
