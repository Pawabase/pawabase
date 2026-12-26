//! Asking npm about packages.

use std::collections::{BTreeMap, HashMap};

use kernel::Result;
use serde::Deserialize;

use super::Packages;

/// The longest list of versions that is read.
const LARGEST_LIST: usize = 60 << 20;

/// What npm has under a name: every version, and the tags that point at some.
#[derive(Deserialize)]
pub struct About {
    #[serde(default)]
    pub versions: HashMap<String, Manifest>,
    #[serde(default, rename = "dist-tags")]
    pub tags: HashMap<String, String>,
}
/// What one version says it needs.
#[derive(Clone, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Manifest {
    pub dist: Dist,
    #[serde(default)]
    pub dependencies: BTreeMap<String, String>,
    #[serde(default)]
    pub peer_dependencies: BTreeMap<String, String>,
    #[serde(default)]
    pub peer_dependencies_meta: HashMap<String, PeerMeta>,
    #[serde(default)]
    pub optional_dependencies: BTreeMap<String, String>,
}
/// Whether a peer may be missing.
#[derive(Clone, Deserialize)]
pub struct PeerMeta {
    #[serde(default)]
    pub optional: bool,
}
/// Where a version is downloaded, and its checksums.
#[derive(Clone, Deserialize)]
pub struct Dist {
    pub tarball: String,
    #[serde(default)]
    pub integrity: String,
    #[serde(default)]
    pub shasum: String,
}
impl Packages {
    /// Everything npm has under a name.
    pub(super) async fn about(&self, name: &str) -> Result<About, String> {
        let raw = self
            .get(
                name,
                &format!("{}/{}", self.registry, name.replace('/', "%2F")),
                LARGEST_LIST,
            )
            .await?
            .ok_or_else(|| format!("There is no package called \"{name}\" on npm."))?;
        serde_json::from_slice(&raw)
            .map_err(|_| format!("npm's answer about {name} could not be read."))
    }
    /// Reads an address of the registry. `None`: there is nothing there.
    pub(super) async fn get(
        &self,
        name: &str,
        url: &str,
        largest: usize,
    ) -> Result<Option<Vec<u8>>, String> {
        let away = |_| "npm could not be reached. Try again in a moment.".to_owned();
        let mut reply = self
            .http
            .get(url)
            .header("accept", "application/vnd.npm.install-v1+json, */*")
            .send()
            .await
            .map_err(away)?;
        if reply.status() == 404 {
            return Ok(None);
        }
        if !reply.status().is_success() {
            return Err(format!(
                "npm answered {} for {name}. Try again in a moment.",
                reply.status().as_u16()
            ));
        }
        let mut out = Vec::new();
        while let Some(part) = reply.chunk().await.map_err(away)? {
            if out.len() + part.len() > largest {
                return Err(format!("{name} is larger than {} MB.", largest >> 20));
            }
            out.extend_from_slice(&part);
        }
        Ok(Some(out))
    }
}
