//! Writing a file whose size nobody knows yet.

use crate::{
    Backend, How, Info, Part, Storage,
    put::{checked, how, too_large, write},
};
use ax1s_core::{Error, IntoSize, Result};
use bytes::{Bytes, BytesMut};
use std::{fmt, mem, sync::Arc};
use tokio::{runtime::Handle, task::JoinSet};

/// S3 takes no smaller parts, and no more of them.
pub(crate) const LEAST: usize = 5 << 20;
pub(crate) const PART: usize = 8 << 20;
pub(crate) const MOST: u32 = 10_000;

/// A file that is written a piece at a time. Small ones go in one piece, larger ones in parts, a
/// few at once.
///
/// ```
/// # use ax1s_storage::Storage;
/// # tokio::runtime::Runtime::new()?.block_on(async {
/// # let files = Storage::memory();
/// let mut export = files.write("export.csv");
/// for line in ["name,age\n", "Ada,36\n"] {
///     export.push(line).await?;
/// }
/// let info = export.finish().await?;
/// # assert_eq!(info.size, 16);
/// # ax1s_core::Result::<()>::Ok(())
/// # })?;
/// # ax1s_core::Result::<()>::Ok(())
/// ```
///
/// Until [`Writer::finish`] there is no file, and without it there never is one: dropping it takes
/// back what was sent.
#[must_use = "without `finish` there is no file"]
pub struct Writer {
    files: Storage,
    name: String,
    how: How,
    limit: u64,
    part_size: usize,
    at_once: usize,
    buffer: BytesMut,
    size: u64,
    sent: Option<Sent>,
    failed: bool,
}

/// What there already is of a file in parts.
struct Sent {
    backend: Arc<dyn Backend>,
    name: Arc<str>,
    id: Arc<str>,
    count: u32,
    parts: Vec<Part>,
    tasks: JoinSet<Result<Part>>,
    done: bool,
}

how!(Writer);

impl Writer {
    pub(crate) fn new(files: &Storage, name: String) -> Self {
        Self {
            files: files.clone(),
            name,
            how: How::default(),
            limit: u64::MAX,
            part_size: PART,
            at_once: 4,
            buffer: BytesMut::new(),
            size: 0,
            sent: None,
            failed: false,
        }
    }

    pub(crate) fn how(mut self, how: How) -> Self {
        self.how = how;
        self
    }

    /// Only when there is no file with this name: otherwise [`Writer::finish`] gives `exists`.
    pub fn only_new(mut self) -> Self {
        self.how.only_new = true;
        self
    }

    /// Only when the file there still has this etag: otherwise [`Writer::finish`] gives `changed`.
    pub fn only_if(mut self, etag: impl Into<String>) -> Self {
        self.how.only_if = Some(etag.into());
        self
    }

    /// The most it can have.
    #[track_caller]
    pub fn limit(self, most: impl IntoSize) -> Self {
        self.limit_to(most.into_size() as u64)
    }

    pub(crate) fn limit_to(mut self, most: u64) -> Self {
        self.limit = most;
        self
    }

    /// How large a part is: 8 MB without this, and never less than 5. There can be 10,000 parts,
    /// so 8 MB is enough for 80 GB.
    #[track_caller]
    pub fn part_size(mut self, size: impl IntoSize) -> Self {
        self.part_size = size.into_size().max(LEAST);
        self
    }

    /// How many parts are on their way at once: 4 without this. Each of them is in memory.
    pub fn at_once(mut self, count: usize) -> Self {
        self.at_once = count.max(1);
        self
    }

    /// Adds a piece. It waits when more comes than can be sent.
    pub async fn push(&mut self, piece: impl Into<Bytes>) -> Result {
        if self.failed {
            return Err(Error::internal("An earlier piece of this file was not written."));
        }
        // When this is dropped halfway, a piece may be missing.
        self.failed = true;
        self.add(piece.into()).await?;
        self.failed = false;
        Ok(())
    }

    async fn add(&mut self, mut piece: Bytes) -> Result {
        self.size += piece.len() as u64;
        if self.size > self.limit {
            return Err(too_large());
        }
        while self.buffer.len() + piece.len() >= self.part_size {
            let part = if self.buffer.is_empty() {
                piece.split_to(self.part_size) // Large pieces are not copied.
            } else {
                let rest = piece.split_to(self.part_size - self.buffer.len());
                self.buffer.extend_from_slice(&rest);
                mem::take(&mut self.buffer).freeze()
            };
            self.send(part).await?;
        }
        if self.sent.is_some() && self.buffer.is_empty() && !piece.is_empty() {
            // It is a large file: one step to the size of a part, not many small ones.
            self.buffer.reserve(self.part_size);
        }
        self.buffer.extend_from_slice(&piece);
        Ok(())
    }

    async fn send(&mut self, bytes: Bytes) -> Result {
        if self.sent.is_none() {
            let name: Arc<str> = self.files.full(&self.name)?.into();
            let how = checked(mem::take(&mut self.how), &self.name)?;
            let backend = self.files.backend.clone();
            let id = backend.start(&name, &how, self.part_size as u64).await?.into();
            self.how = how;
            let (parts, tasks) = (Vec::new(), JoinSet::new());
            self.sent = Some(Sent { backend, name, id, count: 0, parts, tasks, done: false });
        }
        let sent = self.sent.as_mut().expect("it was just begun");
        while sent.tasks.len() >= self.at_once {
            sent.arrived().await?;
        }
        if sent.count == MOST {
            return Err(Error::too_large(
                "The file has more than 10,000 parts. Say a larger `part_size`.",
            ));
        }
        sent.count += 1;
        let (backend, name, id) = (sent.backend.clone(), sent.name.clone(), sent.id.clone());
        let number = sent.count;
        sent.tasks.spawn(async move { backend.part(&name, &id, number, bytes).await });
        Ok(())
    }

    /// Makes it a file.
    pub async fn finish(mut self) -> Result<Info> {
        if self.failed {
            return Err(Error::internal("A piece of this file was not written."));
        }
        let rest = mem::take(&mut self.buffer).freeze();
        if self.sent.is_none() {
            return write(&self.files, &self.name, rest, mem::take(&mut self.how)).await;
        }
        if !rest.is_empty() {
            self.send(rest).await?;
        }
        let sent = self.sent.as_mut().expect("it was begun");
        while !sent.tasks.is_empty() {
            sent.arrived().await?;
        }
        sent.parts.sort_by_key(|part| part.number);
        let info = sent.backend.finish(&sent.name, &sent.id, &sent.parts, &self.how).await?;
        sent.done = true;
        Ok(self.files.own(info))
    }
}

impl Sent {
    async fn arrived(&mut self) -> Result {
        if let Some(part) = self.tasks.join_next().await {
            self.parts.push(part??);
        }
        Ok(())
    }
}

impl Drop for Sent {
    fn drop(&mut self) {
        if self.done {
            return;
        }
        let (backend, name, id) = (self.backend.clone(), self.name.clone(), self.id.clone());
        let mut tasks = mem::take(&mut self.tasks);
        let Ok(runtime) = Handle::try_current() else {
            return; // The program is ending. `Storage::sweep` finds it.
        };
        runtime.spawn(async move {
            tasks.shutdown().await;
            if let Err(error) = backend.cancel(&name, &id).await {
                tracing::warn!("parts of {name} are left, until `sweep`: {error}");
            }
        });
    }
}

impl fmt::Debug for Writer {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Writer({:?}, {} bytes)", self.name, self.size)
    }
}
