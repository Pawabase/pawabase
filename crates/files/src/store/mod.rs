//! Where the bytes are. A blob is written whole, once, under a name of its own, and never
//! changes.
//!
//! There are two stores: a folder beside the database, and S3 or anything that speaks like it.
//! Which one a project has depends on `S3_BUCKET` alone, and nothing outside this module can
//! tell them apart except by [`Store::direct`].

pub mod local;
pub mod s3;
pub mod signature;

use std::{path::Path, sync::Arc, time::Duration};

use bytes::Bytes;
use futures::stream::BoxStream;
use kernel::settings::Settings;

/// The bytes of a blob as they come.
pub type Stream = BoxStream<'static, std::io::Result<Bytes>>;

/// What the store itself allows to a blob without us in between.
pub enum Direct<'a> {
    Get {
        content_type: &'a str,
        disposition: &'a str,
    },
    Put {
        size: i64,
        content_type: &'a str,
    },
}

#[async_trait::async_trait]
pub trait Store: Send + Sync {
    /// Takes the file at `from`. When this fails nothing of it can be read.
    async fn put(&self, blob: &str, from: &Path, size: u64, sha256: &str) -> anyhow::Result<()>;
    /// The bytes from the first to the last one asked for, or nothing when there is no such blob.
    async fn get(&self, blob: &str, first: u64, last: u64) -> anyhow::Result<Option<Stream>>;
    /// Its size, if it is there.
    async fn size(&self, blob: &str) -> anyhow::Result<Option<u64>>;
    /// Another blob with the same bytes, or false when there are none.
    async fn copy(&self, from: &str, to: &str) -> anyhow::Result<bool>;
    async fn delete(&self, blob: &str) -> anyhow::Result<()>;
    /// An address at the store itself, where it has any.
    fn direct(&self, _blob: &str, _what: Direct<'_>, _lasts: Duration) -> Option<String> {
        None
    }
}

/// The bucket in the settings, or a folder beside the database.
pub async fn open(settings: &Settings) -> anyhow::Result<Arc<dyn Store>> {
    match &settings.storage.bucket {
        Some(_) => Ok(Arc::new(s3::S3Store::open(&settings.storage)?)),
        None => Ok(Arc::new(
            local::FolderStore::open(settings.data.join("files/blobs")).await?,
        )),
    }
}
