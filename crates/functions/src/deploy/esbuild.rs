//! Running esbuild, and reading what it says it read.

use std::collections::BTreeMap;
use std::path::Path;
use std::process::Stdio;
use std::time::Duration;

use serde::Deserialize;
use tokio::io::AsyncWriteExt;
use tokio::process::Command;
use tokio::time::timeout;

use super::builder::Builder;
use crate::deploy::problems::{Problems, problem, read_problems};

/// How long one run may take.
const BUILD: Duration = Duration::from_secs(20);

/// The options of every run.
const ALWAYS: [&str; 10] = [
    "--bundle",
    "--format=cjs",
    "--target=es2022",
    "--loader=ts",
    "--sourcefile=function.ts",
    "--outfile=out.js",
    "--metafile=meta.json",
    "--log-level=error",
    "--log-limit=20",
    "--color=false",
];

/// The options of the run that makes the script.
pub const BUNDLE: [&str; 9] = [
    "--minify-syntax",
    "--minify-whitespace",
    "--keep-names",
    "--legal-comments=none",
    "--platform=browser",
    "--main-fields=browser,module,main",
    "--conditions=worker,browser",
    "--define:process.env.NODE_ENV=\"production\"",
    "--define:import.meta.url=\"file:///function.js\"",
];

/// What esbuild read, by file.
#[derive(Deserialize)]
pub struct Meta {
    pub inputs: BTreeMap<String, Input>,
}
/// One file, and what it imports.
#[derive(Deserialize)]
pub struct Input {
    #[serde(default)]
    pub imports: Vec<Import>,
}
/// One import. `external`: left for the runner to find.
#[derive(Deserialize)]
pub struct Import {
    pub path: String,
    #[serde(default)]
    pub external: bool,
}
impl Builder {
    /// Runs esbuild on `source` in `folder`.
    pub(super) async fn esbuild(
        &self,
        source: &str,
        folder: &Path,
        options: &[String],
    ) -> Result<(), Problems> {
        let ours = |error: std::io::Error| {
            tracing::error!(%error, esbuild = %self.esbuild.display(), "esbuild could not be run");
            problem("Functions cannot be built on this server: esbuild is missing or cannot run.")
        };
        let mut child = Command::new(&self.esbuild)
            .args(ALWAYS)
            .args(options)
            .current_dir(folder)
            .env_clear()
            .env("GOMAXPROCS", "2")
            .env("GOMEMLIMIT", "128MiB")
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .kill_on_drop(true)
            .spawn()
            .map_err(ours)?;
        let mut input = child.stdin.take();
        let done = async {
            if let Some(input) = &mut input {
                let _ = input.write_all(source.as_bytes()).await;
            }
            drop(input);
            child.wait_with_output().await
        };
        let done = timeout(BUILD, done)
            .await
            .map_err(|_| problem("Building it took too long."))?
            .map_err(ours)?;
        if done.status.success() {
            Ok(())
        } else {
            Err(read_problems(&String::from_utf8_lossy(&done.stderr)))
        }
    }
}

/// What esbuild read, refused when any of it is a file of this machine: `import x from "/data/…"` would put it in the function.
pub fn inside(folder: &Path) -> Result<Meta, Problems> {
    let meta: Meta = std::fs::read(folder.join("meta.json"))
        .ok()
        .and_then(|raw| serde_json::from_slice(&raw).ok())
        .ok_or_else(|| problem("The function could not be built."))?;
    let mine = |path: &str| {
        if matches!(path, "function.ts" | "<stdin>") {
            return true;
        }
        let path = folder.join(
            path.strip_prefix("(disabled):")
                .or(path.strip_prefix("disabled:"))
                .unwrap_or(path),
        );
        !path.exists() && !path.components().any(|c| c.as_os_str() == "..")
            || path
                .canonicalize()
                .is_ok_and(|real| real.starts_with(folder))
    };
    if meta.inputs.keys().all(|path| mine(path)) {
        Ok(meta)
    } else {
        Err(problem(
            "A function is one file: it can import npm packages, not files.",
        ))
    }
}
