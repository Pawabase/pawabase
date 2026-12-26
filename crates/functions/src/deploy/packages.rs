//! Packages from npm, fetched for a deploy: the versions are worked out here and written down, so the next deploy gets the same ones.
//!
//! Nothing a package brings is run: its files are checked against the registry's checksum, unpacked, bundled into the function and thrown away. Only the
//! downloads are kept, up to a limit, so deploying again is quick.

use std::{collections::{BTreeMap, HashMap, HashSet}, io::Read, path::{Component, Path, PathBuf}, sync::{Arc, LazyLock, atomic::{AtomicU64, Ordering}}, time::Duration};
use base64::{Engine, engine::general_purpose::STANDARD as B64};
use futures::StreamExt;
use regex::Regex;
use serde::Deserialize;
use sha2::{Digest, Sha512};
use super::semver::best;

const MOST: usize = 200;
const LARGEST_DOWNLOAD: usize = 20 << 20;
const LARGEST_LIST: usize = 60 << 20;
const LARGEST_UNPACKED: u64 = 120 << 20;
const KEPT: u64 = 100 << 20;
const AT_ONCE: usize = 8;
/// Files a bundle never reads: most of what packages weigh.
const SKIPPED: [&str; 9] = [".d.ts", ".d.mts", ".d.cts", ".map", ".md", ".markdown", ".flow", ".node", ".wasm"];
static NAME: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^(@[a-z0-9~-][a-z0-9._~-]*/)?[a-zA-Z0-9~_-][a-zA-Z0-9._~-]*$").expect("a pattern of ours"));

/// `@scope/name/part` and `name/part` → the package they are from.
pub fn package_of(imported: &str) -> String { imported.split('/').take(if imported.starts_with('@') { 2 } else { 1 }).collect::<Vec<_>>().join("/") }

#[derive(Deserialize)] struct About { #[serde(default)] versions: HashMap<String, Manifest>, #[serde(default, rename = "dist-tags")] tags: HashMap<String, String> }
#[derive(Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
struct Manifest {
    dist: Dist, #[serde(default)] dependencies: BTreeMap<String, String>, #[serde(default)] peer_dependencies: BTreeMap<String, String>, #[serde(default)] peer_dependencies_meta: HashMap<String, Meta>,
    #[serde(default)] optional_dependencies: BTreeMap<String, String>,
}
#[derive(Clone, Deserialize)] struct Meta { #[serde(default)] optional: bool }
#[derive(Clone, Deserialize)] struct Dist { tarball: String, #[serde(default)] integrity: String, #[serde(default)] shasum: String }
type Id = (String, String);

pub struct Packages { folder: PathBuf, registry: String, http: reqwest::Client }
#[derive(Default)]
pub struct Installed { pub versions: BTreeMap<String, String>, pub lock: BTreeMap<String, String> }

impl Packages {
    pub fn new(folder: PathBuf, registry: &str) -> reqwest::Result<Self> {
        let http = reqwest::Client::builder().timeout(Duration::from_secs(45)).connect_timeout(Duration::from_secs(8)).redirect(reqwest::redirect::Policy::none()).user_agent("Pawabase/1").build()?;
        Ok(Self { folder, registry: registry.trim_end_matches('/').into(), http })
    }
    /// Puts `wanted` (`{name: range}`) and all they need in `into`. `lock` is what an earlier deploy settled on, `{"name@range": version}`.
    pub async fn install(&self, into: &Path, wanted: &BTreeMap<String, String>, lock: &BTreeMap<String, String>) -> Result<Installed, String> {
        tokio::fs::create_dir_all(&self.folder).await.map_err(ours)?;
        // first every version, then every download: what needs what is known before anything is unpacked
        let (mut about, mut used) = (HashMap::<String, About>::new(), BTreeMap::new());
        let mut chosen: BTreeMap<Id, (Manifest, Vec<(String, String)>)> = BTreeMap::new();
        let mut open: Vec<(String, String)> = wanted.iter().map(|(n, r)| (n.clone(), r.clone())).collect();
        let mut settled: HashMap<(String, String), Id> = HashMap::new();
        while !open.is_empty() {
            let mut names = HashSet::new();
            for (name, range) in &open {
                let (name, _) = real(name, range);
                if !NAME.is_match(name) { return Err(format!("\"{name}\" is not the name of a package.")); }
                if !about.contains_key(name) { names.insert(name.to_owned()); }
            }
            let questions: Vec<_> = names.into_iter().map(|name| async move { let found = self.about(&name).await; (name, found) }).collect();
            let mut asked = futures::stream::iter(questions).buffer_unordered(AT_ONCE);
            while let Some((name, found)) = asked.next().await { about.insert(name, found?); }
            drop(asked);
            let mut more = Vec::new();
            for (name, range) in open.drain(..) {
                let (its, range_of_it) = real(&name, &range);
                let known = &about[its];
                let key = format!("{name}@{range}");
                let version = lock.get(&key).filter(|v| known.versions.contains_key(*v)).cloned().or_else(|| best(range_of_it, known.versions.keys(), &known.tags)).filter(|v| known.versions.contains_key(v))
                    .ok_or_else(|| format!("There is no version {range_of_it} of {its} on npm."))?;
                used.insert(key, version.clone());
                let id = (its.to_owned(), version);
                settled.insert((name, range), id.clone());
                if chosen.contains_key(&id) { continue; }
                if chosen.len() == MOST { return Err(format!("It needs more than {MOST} packages.")); }
                let manifest = known.versions[&id.1].clone();
                let mut needs: BTreeMap<String, String> = manifest.peer_dependencies.iter().filter(|(peer, _)| !manifest.peer_dependencies_meta.get(*peer).is_some_and(|m| m.optional)).map(|(n, r)| (n.clone(), r.clone())).collect();
                needs.extend(manifest.dependencies.clone());
                needs.retain(|need, _| !manifest.optional_dependencies.contains_key(need) && *need != id.0); // optional: mostly native code for one kind of machine
                let needs: Vec<_> = needs.into_iter().collect();
                more.extend(needs.iter().filter(|need| !settled.contains_key(*need)).cloned());
                chosen.insert(id, (manifest, needs));
            }
            more.sort();
            more.dedup();
            open = more;
        }
        let room = Arc::new(AtomicU64::new(0));
        let fetches: Vec<_> = chosen.iter().map(|((name, version), (manifest, _))| self.fetch(name, version, manifest, place(into, name, version), room.clone())).collect();
        let mut fetching = futures::stream::iter(fetches).buffer_unordered(AT_ONCE);
        while let Some(done) = fetching.next().await { done?; }
        drop(fetching);
        // each version of a package has a folder of its own, with links beside it to the versions it asked for
        for ((name, version), (_, needs)) in &chosen {
            let beside = into.join("store").join(folder(name, version)).join("node_modules");
            for (need, range) in needs { let id = &settled[&(need.clone(), range.clone())]; link(&beside.join(need), &place(into, &id.0, &id.1)).map_err(ours)?; }
        }
        let mut versions = BTreeMap::new();
        for (name, range) in wanted {
            let id = &settled[&(name.clone(), range.clone())];
            link(&into.join("node_modules").join(name), &place(into, &id.0, &id.1)).map_err(ours)?;
            versions.insert(name.clone(), id.1.clone());
        }
        let folder = self.folder.clone();
        let _ = tokio::task::spawn_blocking(move || trim(&folder)).await;
        Ok(Installed { versions, lock: used })
    }
    async fn about(&self, name: &str) -> Result<About, String> {
        let raw = self.get(name, &format!("{}/{}", self.registry, name.replace('/', "%2F")), LARGEST_LIST).await?.ok_or_else(|| format!("There is no package called \"{name}\" on npm."))?;
        serde_json::from_slice(&raw).map_err(|_| format!("npm's answer about {name} could not be read."))
    }
    async fn get(&self, name: &str, url: &str, largest: usize) -> Result<Option<Vec<u8>>, String> {
        let away = |_| "npm could not be reached. Try again in a moment.".to_owned();
        let mut reply = self.http.get(url).header("accept", "application/vnd.npm.install-v1+json, */*").send().await.map_err(away)?;
        if reply.status() == 404 { return Ok(None); }
        if !reply.status().is_success() { return Err(format!("npm answered {} for {name}. Try again in a moment.", reply.status().as_u16())); }
        let mut out = Vec::new();
        while let Some(part) = reply.chunk().await.map_err(away)? {
            if out.len() + part.len() > largest { return Err(format!("{name} is larger than {} MB.", largest >> 20)); }
            out.extend_from_slice(&part);
        }
        Ok(Some(out))
    }
    async fn fetch(&self, name: &str, version: &str, manifest: &Manifest, to: PathBuf, room: Arc<AtomicU64>) -> Result<(), String> {
        let (dist, kept) = (manifest.dist.clone(), self.folder.join(format!("{}.tgz", &kernel::crypto::sha256(&format!("{name}@{version}"))[..32])));
        let raw = match tokio::fs::read(&kept).await {
            Ok(raw) if is_intact(&raw, &dist) => { let _ = std::fs::File::open(&kept).and_then(|f| f.set_modified(std::time::SystemTime::now())); raw }
            _ => {
                if !dist.tarball.starts_with(&format!("{}/", self.registry)) { return Err(format!("{name} is not kept on npm itself, so it cannot be installed.")); }
                let raw = self.get(name, &dist.tarball, LARGEST_DOWNLOAD).await?.ok_or_else(|| format!("npm does not have {name} {version} any more."))?;
                if !is_intact(&raw, &dist) { return Err(format!("What npm sent for {name} {version} does not match its checksum, so it was not used.")); }
                let part = kept.with_extension(kernel::crypto::word(6));
                if tokio::fs::write(&part, &raw).await.is_ok() { let _ = tokio::fs::rename(&part, &kept).await; }
                raw
            }
        };
        let what = format!("{name} {version}");
        tokio::task::spawn_blocking(move || unpack(&raw, &to, &room)).await.map_err(ours)?.map_err(|error| match error { None => format!("Its packages are larger than {} MB.", LARGEST_UNPACKED >> 20), Some(error) => format!("{what} could not be unpacked: {error}") })
    }
}
fn ours(error: impl std::fmt::Display) -> String { tracing::error!(%error, "packages could not be installed"); "Its packages could not be installed.".into() }
/// `npm:other@^1` is another package under this name.
fn real<'a>(name: &'a str, range: &'a str) -> (&'a str, &'a str) {
    let Some(alias) = range.strip_prefix("npm:") else { return (name, range.trim()) };
    match alias.rfind('@') { Some(at) if at > 0 => (&alias[..at], &alias[at + 1..]), _ => (alias, "latest") }
}
fn folder(name: &str, version: &str) -> String { format!("{}@{version}", name.replace('/', "+")) }
fn place(into: &Path, name: &str, version: &str) -> PathBuf { into.join("store").join(folder(name, version)).join("node_modules").join(name) }
fn link(at: &Path, to: &Path) -> std::io::Result<()> {
    if let Some(parent) = at.parent() { std::fs::create_dir_all(parent)?; }
    if at.is_symlink() { return Ok(()); }
    std::os::unix::fs::symlink(to, at)
}
fn is_intact(raw: &[u8], dist: &Dist) -> bool {
    let strong: Vec<&str> = dist.integrity.split_whitespace().filter_map(|part| part.strip_prefix("sha512-")).collect();
    // all that the registry has for old packages
    if strong.is_empty() { return !dist.shasum.is_empty() && hex::encode(sha1::Sha1::digest(raw)) == dist.shasum; }
    let is = B64.encode(Sha512::digest(raw));
    strong.iter().any(|part| part.split('?').next() == Some(&is))
}
/// Unpacks the plain files, without the archive's own top folder. `None`: there is no room for them.
fn unpack(raw: &[u8], to: &Path, room: &AtomicU64) -> Result<(), Option<std::io::Error>> {
    let mut archive = tar::Archive::new(flate2::read::GzDecoder::new(raw).take(LARGEST_UNPACKED * 2));
    std::fs::create_dir_all(to).map_err(Some)?;
    for entry in archive.entries().map_err(Some)? {
        let mut entry = entry.map_err(Some)?;
        let path = entry.path().map_err(Some)?.into_owned();
        let inside: PathBuf = path.components().filter(|c| *c != Component::CurDir).skip(1).collect();
        let plain = inside.components().all(|c| matches!(c, Component::Normal(_))) && inside.components().next().is_some();
        if !entry.header().entry_type().is_file() || !plain || SKIPPED.iter().any(|end| inside.to_string_lossy().ends_with(end)) { continue; }
        if room.fetch_add(entry.size(), Ordering::Relaxed) + entry.size() > LARGEST_UNPACKED { return Err(None); }
        let file = to.join(&inside);
        if let Some(parent) = file.parent() { std::fs::create_dir_all(parent).map_err(Some)?; }
        std::io::copy(&mut entry, &mut std::fs::File::create(&file).map_err(Some)?).map_err(Some)?;
    }
    let about = to.join("package.json");
    if !about.exists() { std::fs::write(about, "{}").map_err(Some)?; }
    Ok(())
}
fn trim(folder: &Path) {
    let Ok(found) = std::fs::read_dir(folder) else { return };
    let mut kept: Vec<_> = found.flatten().filter_map(|f| { let about = f.metadata().ok()?; Some((about.modified().ok()?, about.len(), f.path())) }).collect();
    kept.sort_by_key(|(at, ..)| std::cmp::Reverse(*at));
    let mut total = 0;
    for (_, size, path) in kept { total += size; if total > KEPT { let _ = std::fs::remove_file(path); } }
}
