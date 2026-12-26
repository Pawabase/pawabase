//! Finished pictures on disk, in one folder for each blob, so that they go together with it.

use std::{
    path::PathBuf,
    time::{Duration, SystemTime},
};

use tokio::fs;

use crate::{pictures::MOST_KEPT, state::Files};

impl Files {
    /// The folder of all results made from one blob.
    pub(crate) fn kept(&self, blob: &str) -> PathBuf {
        self.cache.join(blob)
    }

    /// Removes every result made from a blob that is gone.
    pub async fn forget_pictures(&self, blob: &str) {
        let _ = fs::remove_dir_all(self.kept(blob)).await;
    }

    /// Lets go of the results nobody asked for the longest.
    pub async fn trim_pictures(&self) -> std::io::Result<()> {
        let root = self.cache.clone();
        tokio::task::spawn_blocking(move || {
            let mut all: Vec<(SystemTime, u64, PathBuf)> = vec![];
            for folder in std::fs::read_dir(&root)?.flatten() {
                let _ = std::fs::remove_dir(folder.path()); // only goes when it is empty
                for file in std::fs::read_dir(folder.path())
                    .into_iter()
                    .flatten()
                    .flatten()
                {
                    if let Ok(m) = file.metadata() {
                        all.push((
                            m.modified().unwrap_or(SystemTime::UNIX_EPOCH),
                            m.len(),
                            file.path(),
                        ));
                    }
                }
            }
            let mut held: u64 = all.iter().map(|f| f.1).sum();
            if held <= MOST_KEPT {
                return Ok(());
            }
            all.sort();
            for (_, size, file) in all {
                if held <= MOST_KEPT / 4 * 3 {
                    break;
                }
                if std::fs::remove_file(file).is_ok() {
                    held -= size;
                }
            }
            Ok(())
        })
        .await
        .map_err(std::io::Error::other)?
    }
}

/// Reads a result, and notes that it was wanted.
pub(crate) async fn read_cached(place: &PathBuf) -> Option<Vec<u8>> {
    let bytes = fs::read(place).await.ok()?;
    // when it was last wanted, to the hour
    if let Ok(file) = std::fs::File::open(place)
        && file
            .metadata()
            .and_then(|m| m.modified())
            .ok()
            .and_then(|m| m.elapsed().ok())
            .is_some_and(|age| age > Duration::from_secs(3600))
    {
        let _ = file.set_modified(SystemTime::now());
    }
    Some(bytes)
}
