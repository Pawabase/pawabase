//! Unpacking a package's archive.

use std::io::Read;
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

use kernel::Result;

/// The most all packages of a function may come to, unpacked.
pub const LARGEST_UNPACKED: u64 = 120 << 20;

/// Files a bundle never reads: most of what packages weigh.
const SKIPPED: [&str; 9] = [
    ".d.ts",
    ".d.mts",
    ".d.cts",
    ".map",
    ".md",
    ".markdown",
    ".flow",
    ".node",
    ".wasm",
];

/// Unpacks the plain files, without the archive's own top folder. `None`: there is no room for them.
pub fn unpack(raw: &[u8], to: &Path, room: &AtomicU64) -> Result<(), Option<std::io::Error>> {
    let mut archive =
        tar::Archive::new(flate2::read::GzDecoder::new(raw).take(LARGEST_UNPACKED * 2));
    std::fs::create_dir_all(to).map_err(Some)?;
    for entry in archive.entries().map_err(Some)? {
        let mut entry = entry.map_err(Some)?;
        let path = entry.path().map_err(Some)?.into_owned();
        let inside: PathBuf = path
            .components()
            .filter(|c| *c != Component::CurDir)
            .skip(1)
            .collect();
        let plain = inside
            .components()
            .all(|c| matches!(c, Component::Normal(_)))
            && inside.components().next().is_some();
        if !entry.header().entry_type().is_file()
            || !plain
            || SKIPPED
                .iter()
                .any(|end| inside.to_string_lossy().ends_with(end))
        {
            continue;
        }
        if room.fetch_add(entry.size(), Ordering::Relaxed) + entry.size() > LARGEST_UNPACKED {
            return Err(None);
        }
        let file = to.join(&inside);
        if let Some(parent) = file.parent() {
            std::fs::create_dir_all(parent).map_err(Some)?;
        }
        std::io::copy(&mut entry, &mut std::fs::File::create(&file).map_err(Some)?)
            .map_err(Some)?;
    }
    let about = to.join("package.json");
    if !about.exists() {
        std::fs::write(about, "{}").map_err(Some)?;
    }
    Ok(())
}
