//! A store that is a folder on this machine.

use std::{
    io::ErrorKind,
    path::{Path, PathBuf},
};

use anyhow::{Context, Result};
use futures::StreamExt;
use tokio::{
    fs,
    io::{AsyncReadExt, AsyncSeekExt},
};
use tokio_util::io::ReaderStream;

use crate::store::{Store, Stream};

/// Keeps blobs as files below this folder.
pub struct FolderStore(PathBuf);

impl FolderStore {
    /// Makes the folder if it is not there.
    pub async fn open(root: PathBuf) -> Result<Self> {
        fs::create_dir_all(&root)
            .await
            .with_context(|| format!("the folder for files, {}", root.display()))?;
        Ok(Self(root))
    }

    /// Blobs are named by us; the end of a name is random, so folders fill evenly.
    pub(crate) fn path(&self, blob: &str) -> PathBuf {
        self.0
            .join(blob.get(blob.len().saturating_sub(2)..).unwrap_or("_"))
            .join(blob)
    }
}

#[async_trait::async_trait]
impl Store for FolderStore {
    async fn put(&self, blob: &str, from: &Path, _: u64, _: &str) -> Result<()> {
        let (to, from) = (self.path(blob), from.to_owned());
        tokio::task::spawn_blocking(move || -> std::io::Result<()> {
            let folder = to.parent().expect("a folder");
            std::fs::create_dir_all(folder)?;
            // on the disk before it has its name, and the name on the disk before anyone is told
            std::fs::File::open(&from)?.sync_all()?;
            std::fs::rename(&from, &to)?;
            std::fs::File::open(folder)?.sync_all()
        })
        .await??;
        Ok(())
    }

    async fn get(&self, blob: &str, first: u64, last: u64) -> Result<Option<Stream>> {
        let mut file = match fs::File::open(self.path(blob)).await {
            Ok(file) => file,
            Err(e) if e.kind() == ErrorKind::NotFound => return Ok(None),
            Err(e) => return Err(e.into()),
        };
        if first > 0 {
            file.seek(std::io::SeekFrom::Start(first)).await?;
        }
        Ok(Some(
            ReaderStream::with_capacity(file.take((last + 1).saturating_sub(first)), 64 << 10)
                .boxed(),
        ))
    }

    async fn size(&self, blob: &str) -> Result<Option<u64>> {
        match fs::metadata(self.path(blob)).await {
            Ok(m) => Ok(Some(m.len())),
            Err(e) if e.kind() == ErrorKind::NotFound => Ok(None),
            Err(e) => Err(e.into()),
        }
    }

    async fn copy(&self, from: &str, to: &str) -> Result<bool> {
        let (from, to) = (self.path(from), self.path(to));
        fs::create_dir_all(to.parent().expect("a folder")).await?;
        match fs::hard_link(from, to).await {
            Ok(()) => Ok(true),
            Err(e) if e.kind() == ErrorKind::NotFound => Ok(false),
            Err(e) => Err(e.into()),
        }
    }

    async fn delete(&self, blob: &str) -> Result<()> {
        match fs::remove_file(self.path(blob)).await {
            Err(e) if e.kind() != ErrorKind::NotFound => Err(e.into()),
            _ => Ok(()),
        }
    }
}
