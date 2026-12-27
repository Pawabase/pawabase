//! Where the bytes are: a folder beside the database, or a bucket in S3 or anything that speaks
//! like it. Which one a project has depends on `S3_BUCKET` alone.
//!
//! A blob is written whole, once, under a name of its own, and never changes.

use std::time::Duration;

use crate::engine::{Error, Result, settings::Settings};
use anyhow::{anyhow, bail};
use ax1s_core::Kind;
use ax1s_storage::{File, Local, S3, Storage, Writer};

use crate::files::links::no_direct;

/// Parts of a large file on its way in. Each upload holds one of them in memory, and one more is
/// on its way to the store.
const PART: usize = 5 << 20;

/// The bytes of all files.
pub struct Blobs {
    files: Storage,
    /// Whether the store can be asked without us in between.
    direct: bool,
}

/// Blobs are named by us, and the end of a name is random: so folders fill evenly.
fn name(blob: &str) -> String {
    format!("{}/{blob}", blob.get(blob.len().saturating_sub(2)..).unwrap_or("_"))
}

/// Nothing, when the store says that there is no such blob.
fn maybe<T>(found: ax1s_core::Result<T>) -> Result<Option<T>> {
    match found {
        Ok(found) => Ok(Some(found)),
        Err(error) if error.kind() == Kind::NotFound => Ok(None),
        Err(error) => Err(Error::internal(error)),
    }
}

impl Blobs {
    /// The bucket in the settings, or a folder beside the database. Nothing is sent yet.
    pub fn open(settings: &Settings) -> anyhow::Result<Self> {
        let set = &settings.storage;
        let Some(bucket) = &set.bucket else {
            let folder = settings.data.join("files/blobs");
            let files = Storage::local(Local::new(&folder))
                .map_err(|error| anyhow!("the folder for files, {}: {error}", folder.display()))?;
            return Ok(Self { files, direct: false });
        };
        let (Some(id), Some(secret)) = (&set.access_key, &set.secret_key) else {
            bail!("S3_BUCKET is set: S3_ACCESS_KEY and S3_SECRET_KEY are needed too")
        };
        let s3 = match &set.endpoint {
            // Whoever names an address of their own may have a store inside their network.
            Some(address) => S3::at(address, bucket).region(&set.region).without_tls(),
            None => S3::aws(bucket, &set.region),
        };
        let files = Storage::s3(s3.key(id, secret))
            .map_err(|error| anyhow!("S3_ENDPOINT and S3_BUCKET: {error}"))?;
        let prefix = set.prefix.trim_matches('/');
        let files = if prefix.is_empty() {
            files
        } else {
            files.within(prefix).map_err(|error| anyhow!("S3_PREFIX: {error}"))?
        };
        Ok(Self { files, direct: true })
    }

    /// Takes the bytes of a new blob as they come. Nothing of it can be read before
    /// [`Writer::finish`], and nothing is left of it when that never comes.
    pub fn write(&self, blob: &str) -> Writer {
        self.files.write(name(blob)).part_size(PART).at_once(1)
    }

    /// So many bytes from the first one asked for, or nothing when there is no such blob.
    pub async fn read(&self, blob: &str, first: u64, length: u64) -> Result<Option<File>> {
        maybe(self.files.open(name(blob)).range(first..first + length).await)
    }

    /// Its size, if it is there.
    pub async fn size(&self, blob: &str) -> Result<Option<u64>> {
        Ok(maybe(self.files.info(name(blob)).await)?.map(|info| info.size))
    }

    /// Another blob with the same bytes, or false when there are none.
    pub async fn copy(&self, from: &str, to: &str) -> Result<bool> {
        Ok(maybe(self.files.copy(name(from), name(to)).await)?.is_some())
    }

    pub async fn remove(&self, blob: &str) -> Result<()> {
        self.files.remove(name(blob)).await.map_err(Error::internal)
    }

    /// Lets go of parts whose upload was cut off when the program stopped.
    pub async fn sweep(&self) -> Result<()> {
        self.files.sweep(Duration::from_secs(86_400)).await.map(drop).map_err(Error::internal)
    }

    /// An address at the store itself to read a blob from. `save` is the name it is saved under.
    pub async fn read_link(
        &self,
        blob: &str,
        content_type: &str,
        save: Option<String>,
        lasts: Duration,
    ) -> Result<String> {
        self.has_links()?;
        let mut link = self.files.link(name(blob), lasts).content_type(content_type);
        if let Some(save) = save {
            link = link.download(save);
        }
        link.await.map_err(Error::internal)
    }

    /// An address at the store itself to write a blob to: this many bytes, of this type.
    pub async fn write_link(
        &self,
        blob: &str,
        content_type: &str,
        size: u64,
        lasts: Duration,
    ) -> Result<String> {
        self.has_links()?;
        let link = self.files.link(name(blob), lasts).to_write(size).content_type(content_type);
        link.await.map_err(Error::internal)
    }

    fn has_links(&self) -> Result<()> {
        if self.direct { Ok(()) } else { Err(no_direct()) }
    }
}
