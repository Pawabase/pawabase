//! Building a function: finding its packages, fetching them, and putting all of it in one script.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::time::Duration;

use crate::engine::Result;
use tokio::sync::Semaphore;
use tokio::time::timeout;

use crate::engine::settings::Settings;
use crate::functions::deploy::esbuild::{BUNDLE, inside};
use crate::functions::deploy::files::{self, Files};
use crate::functions::deploy::packages::{Installed, Packages, package_of};
use crate::functions::deploy::problems::{Problems, problem};

/// The most code one file of a function is written with.
pub const LARGEST_SOURCE: usize = 256 << 10;

/// The most it may come to with its packages.
const LARGEST_CODE: usize = 4 << 20;

/// How long fetching packages may take.
const INSTALL: Duration = Duration::from_secs(90);

/// esbuild takes a good part of a small machine.
const AT_ONCE: usize = 2;

/// What the runner brings itself (runners/javascript/src/node/index.js): not looked for on npm.
const NODE: [&str; 43] = [
    "assert",
    "assert/strict",
    "async_hooks",
    "buffer",
    "child_process",
    "cluster",
    "constants",
    "crypto",
    "dgram",
    "diagnostics_channel",
    "dns",
    "events",
    "fs",
    "fs/promises",
    "http",
    "http2",
    "https",
    "module",
    "net",
    "os",
    "path",
    "path/posix",
    "perf_hooks",
    "process",
    "punycode",
    "querystring",
    "stream",
    "stream/promises",
    "stream/web",
    "string_decoder",
    "timers",
    "timers/promises",
    "tls",
    "tty",
    "url",
    "util",
    "util/types",
    "v8",
    "vm",
    "worker_threads",
    "zlib",
    "node:test",
    "node:sqlite",
];

/// The client: the runner has it, so it is never bundled.
const OURS: &str = "@pawabase/client";

/// What comes out of a build.
#[derive(Default, Debug)]
pub struct Built {
    pub code: String,
    /// What it imports, with the version of each: `{"zod": "3.25.1"}`.
    pub packages: BTreeMap<String, String>,
    /// Everything under those: `{"name@range": "version"}`.
    pub lock: BTreeMap<String, String>,
}
/// Builds functions, a few at a time.
pub struct Builder {
    pub esbuild: PathBuf,
    pub folder: PathBuf,
    pub packages: Packages,
    pub turns: Semaphore,
}
/// A folder that is gone when the build is over, however it went.
struct Folder(PathBuf);

impl Drop for Folder {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}
impl Builder {
    /// Builds with the project's esbuild, and packages from `registry`.
    pub fn new(settings: &Settings, registry: &str) -> anyhow::Result<Self> {
        Ok(Self {
            esbuild: settings.functions.esbuild.clone(),
            folder: settings.data.join("builds"),
            packages: Packages::new(settings.data.join("packages"), registry)?,
            turns: Semaphore::new(AT_ONCE),
        })
    }
    /// Builds one function: `source` is its main file, `others` what it may import with `./`.
    ///
    /// `pins` are the versions an earlier deploy had, `lock` everything under them; a package that is new gets its latest version.
    pub async fn build(
        &self,
        source: &str,
        others: &Files,
        pins: &BTreeMap<String, String>,
        lock: &BTreeMap<String, String>,
    ) -> Result<Built, Problems> {
        if source.len() > LARGEST_SOURCE {
            return Err(problem(format!("The code is longer than {} KB.", LARGEST_SOURCE >> 10)));
        }
        files::check(source, others)?;
        let ours = |error: std::io::Error| {
            tracing::error!(%error, "a function could not be built");
            problem("The function could not be built: something went wrong on our side.")
        };
        let _turn = self.turns.acquire().await.map_err(|_| problem("The server is stopping."))?;
        let folder = self.folder.join(crate::engine::id());
        std::fs::create_dir_all(&folder).map_err(ours)?;
        let folder = Folder(folder.canonicalize().map_err(ours)?);
        let at = &folder.0;
        files::write(at, others)?;

        self.esbuild(source, at, &["--packages=external".into()]).await?;
        let used: BTreeSet<String> = inside(at)?
            .inputs
            .values()
            .flat_map(|file| &file.imports)
            .filter(|i| {
                i.external && !i.path.starts_with("node:") && !NODE.contains(&i.path.as_str())
            })
            .map(|i| package_of(&i.path))
            .filter(|name| name != OURS)
            .collect();
        let mut installed = Installed::default();
        if !used.is_empty() {
            let wanted = used
                .iter()
                .map(|name| {
                    (name.clone(), pins.get(name).cloned().unwrap_or_else(|| "latest".into()))
                })
                .collect();
            installed = timeout(INSTALL, self.packages.install(at, &wanted, lock))
                .await
                .map_err(|_| problem("Getting its packages took too long. Try again in a moment."))?
                .map_err(problem)?;
        }
        let asks_locales =
            source.contains("locales") || others.values().any(|c| c.contains("locales"));
        if used.contains("zod") && !asks_locales {
            small_zod(at);
        }
        let options: Vec<String> = BUNDLE
            .iter()
            .map(|o| (*o).to_owned())
            .chain(
                NODE.iter()
                    .copied()
                    .chain(["node:*", OURS])
                    .map(|module| format!("--external:{module}")),
            )
            .collect();
        self.esbuild(source, at, &options).await?;
        inside(at)?;
        let code = tokio::fs::read_to_string(at.join("out.js")).await.map_err(ours)?;
        if code.len() > LARGEST_CODE {
            return Err(problem(format!(
                "With its packages the function is larger than {} MB.",
                LARGEST_CODE >> 20
            )));
        }
        Ok(Built { code, packages: installed.versions, lock: installed.lock })
    }
}

/// Its messages in forty languages come with every import of it, and make up half its size.
fn small_zod(folder: &Path) {
    let Ok(found) = std::fs::read_dir(folder.join("store")) else {
        return;
    };
    for problem in found.flatten().filter(|f| f.file_name().to_string_lossy().starts_with("zod@")) {
        let index = problem.path().join("node_modules/zod/v4/locales/index.js");
        if index.exists() {
            let _ = std::fs::write(index, "export { default as en } from \"./en.js\";\n");
        }
    }
}
