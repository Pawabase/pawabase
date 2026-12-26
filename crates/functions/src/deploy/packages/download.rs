//! Downloading packages, and keeping the downloads for the next deploy.

use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::atomic::AtomicU64;

use base64::Engine;
use base64::engine::general_purpose::STANDARD as B64;
use kernel::Result;
use sha2::{Digest, Sha512};

use super::Packages;
use crate::deploy::packages::ours;
use crate::deploy::packages::registry::{Dist, Manifest};
use crate::deploy::packages::unpack::{LARGEST_UNPACKED, unpack};

/// The largest single package.
const LARGEST_DOWNLOAD: usize = 20 << 20;

/// How much of what was downloaded is kept.
const KEPT: u64 = 100 << 20;

impl Packages {
    /// Puts one version's files in `to`, from what is kept or from npm.
    pub(super) async fn fetch(
        &self,
        name: &str,
        version: &str,
        manifest: &Manifest,
        to: PathBuf,
        room: Arc<AtomicU64>,
    ) -> Result<(), String> {
        let (dist, kept) = (
            manifest.dist.clone(),
            self.folder.join(format!(
                "{}.tgz",
                &kernel::crypto::sha256(&format!("{name}@{version}"))[..32]
            )),
        );
        let raw = match tokio::fs::read(&kept).await {
            Ok(raw) if is_intact(&raw, &dist) => {
                let _ = std::fs::File::open(&kept)
                    .and_then(|f| f.set_modified(std::time::SystemTime::now()));
                raw
            }
            _ => {
                if !dist.tarball.starts_with(&format!("{}/", self.registry)) {
                    return Err(format!(
                        "{name} is not kept on npm itself, so it cannot be installed."
                    ));
                }
                let raw = self
                    .get(name, &dist.tarball, LARGEST_DOWNLOAD)
                    .await?
                    .ok_or_else(|| format!("npm does not have {name} {version} any more."))?;
                if !is_intact(&raw, &dist) {
                    return Err(format!(
                        "What npm sent for {name} {version} does not match its \
             checksum, so it was not used."
                    ));
                }
                let part = kept.with_extension(kernel::crypto::word(6));
                if tokio::fs::write(&part, &raw).await.is_ok() {
                    let _ = tokio::fs::rename(&part, &kept).await;
                }
                raw
            }
        };
        let what = format!("{name} {version}");
        tokio::task::spawn_blocking(move || unpack(&raw, &to, &room))
            .await
            .map_err(ours)?
            .map_err(|error| match error {
                None => format!(
                    "Its packages are larger than {} MB.",
                    LARGEST_UNPACKED >> 20
                ),
                Some(error) => format!("{what} could not be unpacked: {error}"),
            })
    }
}

/// Whether a download is what the registry says it is.
fn is_intact(raw: &[u8], dist: &Dist) -> bool {
    let strong: Vec<&str> = dist
        .integrity
        .split_whitespace()
        .filter_map(|part| part.strip_prefix("sha512-"))
        .collect();
    // all that the registry has for old packages
    if strong.is_empty() {
        return !dist.shasum.is_empty() && hex::encode(sha1::Sha1::digest(raw)) == dist.shasum;
    }
    let is = B64.encode(Sha512::digest(raw));
    strong
        .iter()
        .any(|part| part.split('?').next() == Some(&is))
}

/// Lets go of the downloads that were not used for longest, until the rest is within the limit.
pub fn trim(folder: &Path) {
    let Ok(found) = std::fs::read_dir(folder) else {
        return;
    };
    let mut kept: Vec<_> = found
        .flatten()
        .filter_map(|f| {
            let about = f.metadata().ok()?;
            Some((about.modified().ok()?, about.len(), f.path()))
        })
        .collect();
    kept.sort_by_key(|(at, ..)| std::cmp::Reverse(*at));
    let mut total = 0;
    for (_, size, path) in kept {
        total += size;
        if total > KEPT {
            let _ = std::fs::remove_file(path);
        }
    }
}
