//! Loading the runner, and keeping it compiled.
//!
//! Turning `runner.wasm` into machine code takes seconds. The result is kept in a file, so only the
//! first start after an update has to wait for it.

use std::path::PathBuf;

use anyhow::{Context, Result};
use spin_core::Component;
use spin_factors_executor::{ComponentLoader, TriggerDependenciesComposer};

use crate::factors::Factors;

/// Gives Spin the runner, from the kept file when there is one that fits.
pub struct Loader {
    /// The runner as WebAssembly.
    pub runner: PathBuf,
    /// The folder the compiled runner is kept in.
    pub compiled: PathBuf,
}

impl Loader {
    /// The file the compiled runner is kept in.
    ///
    /// It is named after the size and the date of the runner it was made from, rather than being
    /// compared by date: a newer program often brings a file with an older date.
    fn kept(&self) -> Result<PathBuf> {
        let about = std::fs::metadata(&self.runner)
            .with_context(|| format!("no function runner at {}", self.runner.display()))?;
        let changed = about
            .modified()?
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0, |since| since.as_millis());
        Ok(self
            .compiled
            .join(format!("runner-{}-{changed}.cwasm", about.len())))
    }

    /// Removes what was compiled from earlier runners. A file that cannot be removed only takes up
    /// room, so that is no reason to stop.
    fn remove_old(&self) -> Result<()> {
        for file in std::fs::read_dir(&self.compiled)?.flatten() {
            if file.file_name().to_string_lossy().starts_with("runner-") {
                let _ = std::fs::remove_file(file.path());
            }
        }
        Ok(())
    }
}

#[async_trait::async_trait]
impl ComponentLoader<Factors, ()> for Loader {
    async fn load_component(
        &self,
        engine: &wasmtime::Engine,
        _: &spin_app::AppComponent,
        _: &impl TriggerDependenciesComposer,
    ) -> Result<Component> {
        let kept = self.kept()?;
        // SAFETY: only this program writes the file, in a folder of its own. Wasmtime refuses one
        // made by another version or for another processor.
        let open = || unsafe { Component::deserialize_file(engine, &kept) };
        if kept.exists() {
            match open() {
                Ok(component) => return Ok(component),
                Err(error) => tracing::info!(%error, "making the function runner ready again"),
            }
        }
        let wasm = std::fs::read(&self.runner)?;
        // Compiling keeps a processor busy for seconds; other work must not wait for it.
        let made = tokio::task::spawn_blocking({
            let engine = engine.clone();
            move || engine.precompile_component(&wasm)
        })
        .await??;
        std::fs::create_dir_all(&self.compiled)?;
        self.remove_old()?;
        // Written beside it and then renamed, so a program that dies halfway leaves no half file
        // that looks whole.
        let part = self.compiled.join(format!("part-{}", std::process::id()));
        std::fs::write(&part, made)?;
        std::fs::rename(&part, &kept)?;
        // From the file, so its pages are shared and can be let go of.
        Ok(open()?)
    }
}
