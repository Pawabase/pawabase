//! Packages from npm, fetched for a deploy: the versions are worked out here and written down, so
//! the next deploy gets the same ones.
//!
//! Nothing a package brings is run: its files are checked against the registry's checksum,
//! unpacked, bundled into the function and thrown away. Only the downloads are kept, up to a limit,
//! so deploying again is quick.

mod download;
mod registry;
pub mod resolve;
mod unpack;

use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::AtomicU64;
use std::time::Duration;

use futures::StreamExt;
use kernel::Result;

use crate::deploy::packages::download::trim;
use crate::deploy::packages::resolve::Resolved;

/// npm's own registry.
pub const NPM: &str = "https://registry.npmjs.org";

/// How many questions or downloads at the same time.
pub const AT_ONCE: usize = 8;

/// `@scope/name/part` and `name/part` → the package they are from.
pub fn package_of(imported: &str) -> String {
    imported
        .split('/')
        .take(if imported.starts_with('@') { 2 } else { 1 })
        .collect::<Vec<_>>()
        .join("/")
}
/// Fetches packages, and keeps what it downloaded.
pub struct Packages {
    pub folder: PathBuf,
    pub registry: String,
    pub http: reqwest::Client,
}
/// What was installed: the versions of what was asked for, and of everything under it.
#[derive(Default)]
pub struct Installed {
    pub versions: BTreeMap<String, String>,
    pub lock: BTreeMap<String, String>,
}
impl Packages {
    /// Keeps downloads in `folder` and asks `registry`.
    pub fn new(folder: PathBuf, registry: &str) -> reqwest::Result<Self> {
        let http = reqwest::Client::builder()
            .timeout(Duration::from_secs(45))
            .connect_timeout(Duration::from_secs(8))
            .redirect(reqwest::redirect::Policy::none())
            .user_agent("Pawabase/1")
            .build()?;
        Ok(Self {
            folder,
            registry: registry.trim_end_matches('/').into(),
            http,
        })
    }
    /// Puts `wanted` (`{name: range}`) and all they need in `into`. `lock` is what an earlier deploy settled on, `{"name@range": version}`.
    pub async fn install(
        &self,
        into: &Path,
        wanted: &BTreeMap<String, String>,
        lock: &BTreeMap<String, String>,
    ) -> Result<Installed, String> {
        tokio::fs::create_dir_all(&self.folder)
            .await
            .map_err(ours)?;
        // first every version, then every download: what needs what is known before anything is unpacked
        let Resolved {
            chosen,
            settled,
            used,
        } = self.resolve(wanted, lock).await?;
        let room = Arc::new(AtomicU64::new(0));
        let fetches: Vec<_> = chosen
            .iter()
            .map(|((name, version), (manifest, _))| {
                self.fetch(
                    name,
                    version,
                    manifest,
                    place(into, name, version),
                    room.clone(),
                )
            })
            .collect();
        let mut fetching = futures::stream::iter(fetches).buffer_unordered(AT_ONCE);
        while let Some(done) = fetching.next().await {
            done?;
        }
        drop(fetching);
        // each version of a package has a folder of its own, with links beside it to the versions it asked for
        for ((name, version), (_, needs)) in &chosen {
            let beside = into
                .join("store")
                .join(folder(name, version))
                .join("node_modules");
            for (need, range) in needs {
                let id = &settled[&(need.clone(), range.clone())];
                link(&beside.join(need), &place(into, &id.0, &id.1)).map_err(ours)?;
            }
        }
        let mut versions = BTreeMap::new();
        for (name, range) in wanted {
            let id = &settled[&(name.clone(), range.clone())];
            link(
                &into.join("node_modules").join(name),
                &place(into, &id.0, &id.1),
            )
            .map_err(ours)?;
            versions.insert(name.clone(), id.1.clone());
        }
        let folder = self.folder.clone();
        let _ = tokio::task::spawn_blocking(move || trim(&folder)).await;
        Ok(Installed {
            versions,
            lock: used,
        })
    }
}

/// Says something went wrong on our side, and writes down what.
pub fn ours(error: impl std::fmt::Display) -> String {
    tracing::error!(%error, "packages could not be installed");
    "Its packages could not be installed.".into()
}
/// The folder one version of a package has to itself.
fn folder(name: &str, version: &str) -> String {
    format!("{}@{version}", name.replace('/', "+"))
}
/// Where that version's files are, inside its folder.
fn place(into: &Path, name: &str, version: &str) -> PathBuf {
    into.join("store")
        .join(folder(name, version))
        .join("node_modules")
        .join(name)
}
/// Makes a link, with the folders above it. One that is there already stays.
fn link(at: &Path, to: &Path) -> std::io::Result<()> {
    if let Some(parent) = at.parent() {
        std::fs::create_dir_all(parent)?;
    }
    if at.is_symlink() {
        return Ok(());
    }
    std::os::unix::fs::symlink(to, at)
}
