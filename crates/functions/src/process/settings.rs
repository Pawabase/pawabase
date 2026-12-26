//! What the functions process is told when it starts.

use std::path::PathBuf;
use std::time::Duration;

use anyhow::{Context, Result};
use sandbox::{Limits, Sandbox};
use serde::{Deserialize, Serialize};

/// Sent by Core on the first line of our input: an environment can be read by others.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Settings {
    pub socket: PathBuf,
    pub core: PathBuf,
    pub word: String,
    pub runner: PathBuf,
    pub compiled: PathBuf,
    pub memory: usize,
    pub time_ms: u64,
    pub at_once: usize,
    pub private_network: bool,
    pub max_answer: usize,
}
impl Settings {
    /// Reads them from the first line of our input.
    pub fn read() -> Result<Self> {
        let mut line = String::new();
        std::io::stdin().read_line(&mut line)?;
        serde_json::from_str(&line).context("the functions process is started by Pawabase itself")
    }
    /// What a sandbox may use.
    pub fn limits(&self) -> Limits {
        Limits {
            memory: self.memory,
            time: Duration::from_millis(self.time_ms),
            at_once: self.at_once,
            private_network: self.private_network,
            max_answer: self.max_answer,
        }
    }
}

/// Makes the runner ready for this machine, so the first call need not wait for it. For building an image.
pub async fn prepare(settings: &kernel::settings::Settings) -> Result<()> {
    Sandbox::load(
        &settings.functions.runner,
        &compiled(settings),
        Limits {
            at_once: 1,
            ..Default::default()
        },
    )
    .await
    .map(drop)
}

/// Where the runner is kept once it is ready for this machine.
pub(crate) fn compiled(settings: &kernel::settings::Settings) -> PathBuf {
    settings.data.join("runner")
}
