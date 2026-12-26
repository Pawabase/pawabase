//! From what someone wrote (TypeScript or JavaScript) to the one script the runner takes, or which line is wrong.

mod packages;
mod semver;

use std::{collections::{BTreeMap, BTreeSet}, path::{Path, PathBuf}, process::Stdio, sync::LazyLock, time::Duration};
use kernel::{Error, settings::Settings};
use packages::{Packages, package_of};
use regex::Regex;
use serde::{Deserialize, Serialize};
use tokio::{io::AsyncWriteExt, process::Command, sync::Semaphore, time::timeout};

pub const NPM: &str = "https://registry.npmjs.org";
pub const LARGEST_SOURCE: usize = 256 << 10;
const LARGEST_CODE: usize = 4 << 20;
const BUILD: Duration = Duration::from_secs(20);
const INSTALL: Duration = Duration::from_secs(90);
/// esbuild takes a good part of a small machine.
const AT_ONCE: usize = 2;

/// What the runner brings itself (runner/src/node.js): not looked for on npm.
const NODE: [&str; 43] = ["assert", "assert/strict", "async_hooks", "buffer", "child_process", "cluster", "constants", "crypto", "dgram", "diagnostics_channel", "dns", "events", "fs", "fs/promises", "http", "http2", "https",
    "module", "net", "os", "path", "path/posix", "perf_hooks", "process", "punycode", "querystring", "stream", "stream/promises", "stream/web", "string_decoder", "timers", "timers/promises", "tls", "tty", "url", "util", "util/types",
    "v8", "vm", "worker_threads", "zlib", "node:test", "node:sqlite"];
const OURS: &str = "@pawabase/client";
const ALWAYS: [&str; 10] = ["--bundle", "--format=cjs", "--target=es2022", "--loader=ts", "--sourcefile=function.ts", "--outfile=out.js", "--metafile=meta.json", "--log-level=error", "--log-limit=20", "--color=false"];
const BUNDLE: [&str; 9] = ["--minify-syntax", "--minify-whitespace", "--keep-names", "--legal-comments=none", "--platform=browser", "--main-fields=browser,module,main", "--conditions=worker,browser",
    "--define:process.env.NODE_ENV=\"production\"", "--define:import.meta.url=\"file:///function.js\""];
/// esbuild's own words: `✘ [ERROR] Unexpected "}"` and, a line or two below, `    function.ts:3:7:`.
static ERROR: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\[ERROR\] (?P<message>.+?)\n(?:\s*\n)?(?:\s+(?P<file>\S+?):(?P<line>\d+):(?P<column>\d+):)?").expect("a pattern of ours"));

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct Problem { pub message: String, pub line: Option<u32>, pub column: Option<u32> }
pub type Problems = Vec<Problem>;
fn one(message: impl Into<String>) -> Problems { vec![Problem { message: message.into(), line: None, column: None }] }
pub fn refused(problems: Problems) -> Error {
    let message = problems.first().map_or("The function could not be built.".into(), |p| match p.line { Some(line) => format!("Line {line}: {}", p.message), None => p.message.clone() });
    Error::new(http::StatusCode::UNPROCESSABLE_ENTITY, "build_failed", message).details(serde_json::json!(problems))
}

#[derive(Default, Debug)]
pub struct Built {
    pub code: String,
    /// What it imports, with the version of each: `{"zod": "3.25.1"}`.
    pub packages: BTreeMap<String, String>,
    /// Everything under those: `{"name@range": "version"}`.
    pub lock: BTreeMap<String, String>,
}
#[derive(Deserialize)] struct Meta { inputs: BTreeMap<String, Input> }
#[derive(Deserialize)] struct Input { #[serde(default)] imports: Vec<Import> }
#[derive(Deserialize)] struct Import { path: String, #[serde(default)] external: bool }

pub struct Builder { esbuild: PathBuf, folder: PathBuf, packages: Packages, turns: Semaphore }
/// A folder that is gone when the build is over, however it went.
struct Folder(PathBuf);
impl Drop for Folder { fn drop(&mut self) { let _ = std::fs::remove_dir_all(&self.0); } }

impl Builder {
    pub fn new(settings: &Settings, registry: &str) -> anyhow::Result<Self> {
        Ok(Self { esbuild: settings.functions.esbuild.clone(), folder: settings.data.join("builds"), packages: Packages::new(settings.data.join("packages"), registry)?, turns: Semaphore::new(AT_ONCE) })
    }
    /// `pins` are the versions an earlier deploy had, `lock` everything under them; a package that is new gets its latest version.
    pub async fn build(&self, source: &str, pins: &BTreeMap<String, String>, lock: &BTreeMap<String, String>) -> Result<Built, Problems> {
        if source.len() > LARGEST_SOURCE { return Err(one(format!("The code is longer than {} KB.", LARGEST_SOURCE >> 10))); }
        let ours = |error: std::io::Error| { tracing::error!(%error, "a function could not be built"); one("The function could not be built: something went wrong on our side.") };
        let _turn = self.turns.acquire().await.map_err(|_| one("The server is stopping."))?;
        let folder = self.folder.join(kernel::id());
        std::fs::create_dir_all(&folder).map_err(ours)?;
        let folder = Folder(folder.canonicalize().map_err(ours)?);
        let at = &folder.0;

        self.esbuild(source, at, &["--packages=external".into()]).await?;
        let used: BTreeSet<String> = inside(at)?.inputs.values().flat_map(|file| &file.imports).filter(|i| i.external && !i.path.starts_with("node:") && !NODE.contains(&i.path.as_str())).map(|i| package_of(&i.path)).filter(|name| name != OURS).collect();
        let mut installed = packages::Installed::default();
        if !used.is_empty() {
            let wanted = used.iter().map(|name| (name.clone(), pins.get(name).cloned().unwrap_or_else(|| "latest".into()))).collect();
            installed = timeout(INSTALL, self.packages.install(at, &wanted, lock)).await.map_err(|_| one("Getting its packages took too long. Try again in a moment."))?.map_err(one)?;
        }
        if used.contains("zod") && !source.contains("locales") { small_zod(at); }
        let options: Vec<String> = BUNDLE.iter().map(|o| (*o).to_owned()).chain(NODE.iter().copied().chain(["node:*", OURS]).map(|module| format!("--external:{module}"))).collect();
        self.esbuild(source, at, &options).await?;
        inside(at)?;
        let code = tokio::fs::read_to_string(at.join("out.js")).await.map_err(ours)?;
        if code.len() > LARGEST_CODE { return Err(one(format!("With its packages the function is larger than {} MB.", LARGEST_CODE >> 20))); }
        Ok(Built { code, packages: installed.versions, lock: installed.lock })
    }
    async fn esbuild(&self, source: &str, folder: &Path, options: &[String]) -> Result<(), Problems> {
        let ours = |error: std::io::Error| { tracing::error!(%error, esbuild = %self.esbuild.display(), "esbuild could not be run"); one("Functions cannot be built on this server: esbuild is missing or cannot run.") };
        let mut child = Command::new(&self.esbuild).args(ALWAYS).args(options).current_dir(folder).env_clear().env("GOMAXPROCS", "2").env("GOMEMLIMIT", "128MiB")
            .stdin(Stdio::piped()).stdout(Stdio::null()).stderr(Stdio::piped()).kill_on_drop(true).spawn().map_err(ours)?;
        let mut input = child.stdin.take();
        let done = async {
            if let Some(input) = &mut input { let _ = input.write_all(source.as_bytes()).await; }
            drop(input);
            child.wait_with_output().await
        };
        let done = timeout(BUILD, done).await.map_err(|_| one("Building it took too long."))?.map_err(ours)?;
        if done.status.success() { Ok(()) } else { Err(problems(&String::from_utf8_lossy(&done.stderr))) }
    }
}
/// What esbuild read, refused when any of it is a file of this machine: `import x from "/data/…"` would put it in the function.
fn inside(folder: &Path) -> Result<Meta, Problems> {
    let meta: Meta = std::fs::read(folder.join("meta.json")).ok().and_then(|raw| serde_json::from_slice(&raw).ok()).ok_or_else(|| one("The function could not be built."))?;
    let mine = |path: &str| {
        if matches!(path, "function.ts" | "<stdin>") { return true; }
        let path = folder.join(path.strip_prefix("(disabled):").or(path.strip_prefix("disabled:")).unwrap_or(path));
        !path.exists() && !path.components().any(|c| c.as_os_str() == "..") || path.canonicalize().is_ok_and(|real| real.starts_with(folder))
    };
    if meta.inputs.keys().all(|path| mine(path)) { Ok(meta) } else { Err(one("A function is one file: it can import npm packages, not files.")) }
}
/// Its messages in forty languages come with every import of it, and make up half its size.
fn small_zod(folder: &Path) {
    let Ok(found) = std::fs::read_dir(folder.join("store")) else { return };
    for one in found.flatten().filter(|f| f.file_name().to_string_lossy().starts_with("zod@")) {
        let index = one.path().join("node_modules/zod/v4/locales/index.js");
        if index.exists() { let _ = std::fs::write(index, "export { default as en } from \"./en.js\";\n"); }
    }
}
fn problems(said: &str) -> Problems {
    let found: Problems = ERROR.captures_iter(said).map(|found| {
        let (message, file) = (&found["message"], found.name("file").map_or("", |f| f.as_str()));
        let package = file.rsplit_once("node_modules/").map(|(_, inside)| package_of(inside));
        let missing = message.strip_prefix("Could not resolve \"").and_then(|rest| rest.split('"').next());
        let message = match (missing, &package) {
            (Some(name), Some(package)) if name.contains(".node") => format!("\"{package}\" is made for one kind of machine, so functions cannot run it."),
            (Some(name), Some(package)) => format!("\"{package}\" needs \"{name}\", which functions do not have."),
            (Some(name), None) if name.starts_with(['.', '/']) => format!("\"{name}\" was not found. A function is one file: it can import npm packages, not files."),
            (Some(name), None) => format!("\"{name}\" was not found."),
            (None, Some(package)) if message.contains("No loader is configured") => format!("\"{package}\" needs a kind of file functions cannot run."),
            _ => message.to_owned(),
        };
        let number = |name: &str| found.name(name).filter(|_| file == "function.ts").and_then(|n| n.as_str().parse::<u32>().ok());
        Problem { message, line: number("line"), column: number("column").map(|c| c + 1) }
    }).collect();
    if found.is_empty() { one("The function could not be built.") } else { found }
}
