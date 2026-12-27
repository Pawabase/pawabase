//! The storage itself. Everything here works the same wherever the files are.

use crate::{
    Backend, File, How, Info,
    backend::{Ask, exists},
    get::{Get, Open},
    link::Link,
    links::Links,
    list::List,
    local::Local,
    memory::Memory,
    name::{check, check_prefix},
    put::{Data, Put},
    upload::NewUpload,
    writer::Writer,
};
use ax1s_core::{IntoDuration, Kind, Result};
use futures_util::{StreamExt, TryStreamExt, stream};
use std::{borrow::Cow, fmt, sync::Arc, time::SystemTime};

/// Files, wherever they are: in S3, in a folder, or in memory.
///
/// ```
/// use ax1s_storage::Storage;
///
/// # tokio::runtime::Runtime::new()?.block_on(async {
/// let files = Storage::memory();
///
/// files.put("photos/cat.jpg", "a cat").await?;
/// let cat = files.get("photos/cat.jpg").await?;
/// # assert_eq!(cat, "a cat");
/// # ax1s_core::Result::<()>::Ok(())
/// # })?;
/// # ax1s_core::Result::<()>::Ok(())
/// ```
///
/// A clone is the same storage.
#[derive(Clone)]
pub struct Storage {
    pub(crate) backend: Arc<dyn Backend>,
    /// Stands before every name, and ends with a `/`.
    pub(crate) prefix: Arc<str>,
    pub(crate) links: Option<Arc<Links>>,
}

impl Storage {
    /// In S3, or in something that speaks its language: see [`S3`](crate::S3).
    #[cfg(feature = "s3")]
    pub fn s3(s3: crate::S3) -> Result<Self> {
        Ok(Self::custom(crate::s3::Bucket::new(s3)?))
    }

    /// In a folder on this computer, which is made when it does not exist:
    /// `Storage::local("./files")?`. Or with a [`Local`], which can do without waiting for the
    /// disk.
    pub fn local(folder: impl Into<Local>) -> Result<Self> {
        Ok(Self::custom(folder.into().open()?))
    }

    /// In memory, up to 1 GB, until the program ends. For tests.
    pub fn memory() -> Self {
        Self::custom(Memory::default())
    }

    /// Anywhere else.
    pub fn custom(backend: impl Backend) -> Self {
        Self { backend: Arc::new(backend), prefix: "".into(), links: None }
    }

    /// Only what is under this name. Whoever has it cannot see, reach or name anything else.
    ///
    /// ```
    /// # use ax1s_storage::Storage;
    /// # let files = Storage::memory();
    /// let project = files.within("projects/42")?;
    /// project.put("logo.png", "…"); // projects/42/logo.png
    /// assert!(project.within("..").is_err());
    /// # ax1s_core::Result::<()>::Ok(())
    /// ```
    pub fn within(&self, name: impl AsRef<str>) -> Result<Self> {
        let name = name.as_ref().trim_end_matches('/');
        let prefix = format!("{}/", self.full(name)?);
        Ok(Self { prefix: prefix.into(), ..self.clone() })
    }

    /// Writes a file, in place of what is there. Nobody ever sees half of it.
    ///
    /// ```
    /// # use ax1s_storage::Storage;
    /// # tokio::runtime::Runtime::new()?.block_on(async {
    /// # let files = Storage::memory();
    /// # let bytes = "…";
    /// files.put("cat.jpg", bytes).cache("365d").metadata("by", "Ada").only_new().await?;
    /// # ax1s_core::Result::<()>::Ok(())
    /// # })?;
    /// # ax1s_core::Result::<()>::Ok(())
    /// ```
    pub fn put(&self, name: impl Into<String>, data: impl Into<Data>) -> Put {
        Put::new(self, name.into(), data.into())
    }

    /// Writes a file whose size nobody knows yet, a piece at a time.
    pub fn write(&self, name: impl Into<String>) -> Writer {
        Writer::new(self, name.into())
    }

    /// The bytes of a file, up to 64 MB. For a larger one, [`Storage::open`] it.
    pub fn get(&self, name: impl Into<String>) -> Get {
        Get::new(self, name.into())
    }

    /// Opens a file of any size, to be read a piece at a time.
    pub fn open(&self, name: impl Into<String>) -> Open {
        Open::new(self, name.into())
    }

    /// What is known about a file, without reading it.
    pub async fn info(&self, name: impl AsRef<str>) -> Result<Info> {
        let name = self.full(name.as_ref())?;
        Ok(self.own(self.backend.info(&name).await?))
    }

    /// Whether there is such a file.
    pub async fn exists(&self, name: impl AsRef<str>) -> Result<bool> {
        match self.info(name).await {
            Ok(_) => Ok(true),
            Err(error) if error.kind() == Kind::NotFound => Ok(false),
            Err(error) => Err(error),
        }
    }

    /// Removes a file. When there is none, that is fine too.
    pub async fn remove(&self, name: impl AsRef<str>) -> Result {
        self.remove_many([name]).await
    }

    /// Removes all of these, a thousand at a time.
    pub async fn remove_many<N: AsRef<str>>(&self, names: impl IntoIterator<Item = N>) -> Result {
        let names = names.into_iter().map(|name| self.full(name.as_ref()));
        let names: Vec<String> = names.collect::<Result<_>>()?;
        for names in names.chunks(1000) {
            self.backend.remove(names).await?;
        }
        Ok(())
    }

    /// Removes everything in a folder, and says how much that was.
    pub async fn remove_folder(&self, folder: impl AsRef<str>) -> Result<u64> {
        let folder = self.within(folder)?;
        let mut count = 0;
        loop {
            // Always the first page: what was on it is gone.
            let page = folder.list("").await?;
            count += page.files.len() as u64;
            folder.remove_many(page.files.iter().map(|file| &file.name)).await?;
            if page.next.is_none() {
                return Ok(count);
            }
        }
    }

    /// Copies a file, with all that stands beside it, in place of what is there.
    pub async fn copy(&self, from: impl AsRef<str>, to: impl AsRef<str>) -> Result {
        let (from, to) = (self.full(from.as_ref())?, self.full(to.as_ref())?);
        if from == to {
            return self.backend.info(&from).await.map(|_| ());
        }
        self.backend.copy(&from, &to, false).await
    }

    /// Gives a file another name, unless there is one with that name: then it is the error
    /// `exists`. In S3 this is a copy, and then the old one goes.
    pub async fn rename(&self, from: impl AsRef<str>, to: impl AsRef<str>) -> Result {
        let (from, to) = (self.full(from.as_ref())?, self.full(to.as_ref())?);
        if from == to {
            return Err(exists());
        }
        self.backend.copy(&from, &to, true).await?;
        self.backend.remove(&[from]).await
    }

    /// The files whose names begin with this, in order. `""` gives all of them.
    ///
    /// ```
    /// # use ax1s_storage::Storage;
    /// # tokio::runtime::Runtime::new()?.block_on(async {
    /// # let files = Storage::memory();
    /// let page = files.list("photos/").folders().await?;  // what is in this folder
    ///
    /// let mut all = files.list("photos/").all();          // everything under it
    /// while let Some(file) = all.next().await {
    ///     println!("{}", file?.name);
    /// }
    /// # ax1s_core::Result::<()>::Ok(())
    /// # })?;
    /// # ax1s_core::Result::<()>::Ok(())
    /// ```
    pub fn list(&self, prefix: impl Into<String>) -> List {
        List::new(self, prefix.into())
    }

    /// A link with which anyone can read this file for a while, up to 7 days:
    /// `files.link("cat.jpg", "1h").await?`.
    #[track_caller]
    pub fn link(&self, name: impl Into<String>, time: impl IntoDuration) -> Link {
        Link::new(self, name.into(), time.into_duration())
    }

    /// Lets a browser send a file of this size straight to the storage: see
    /// [`Upload`](crate::Upload).
    pub fn upload(&self, name: impl Into<String>, size: u64) -> NewUpload {
        NewUpload::new(self, name.into(), size)
    }

    /// Ends an upload that a browser made. `id` is that of the [`Upload`](crate::Upload).
    pub async fn finish_upload(&self, name: impl AsRef<str>, id: Option<&str>) -> Result<Info> {
        let name = self.full(name.as_ref())?;
        let Some(id) = id else {
            return Ok(self.own(self.backend.info(&name).await?));
        };
        let parts = self.backend.parts(&name, id).await?;
        let info = self.backend.finish(&name, id, &parts, &How::default()).await?;
        Ok(self.own(info))
    }

    /// Ends an upload without a file.
    pub async fn cancel_upload(&self, name: impl AsRef<str>, id: &str) -> Result {
        self.backend.cancel(&self.full(name.as_ref())?, id).await
    }

    /// Forgets uploads that began longer ago than this and were never finished, and says how many.
    /// Their parts take space until then. Once a day is good: `files.sweep("2d")`.
    #[track_caller]
    pub fn sweep(&self, older: impl IntoDuration) -> impl Future<Output = Result<u64>> + Send {
        let before = SystemTime::now().checked_sub(older.into_duration());
        let files = self.clone();
        async move {
            let old = files.backend.unfinished(&files.prefix).await?;
            let old = old.into_iter().filter(|one| before.is_some_and(|at| one.started < at));
            let gone = stream::iter(old).map(|one| {
                let files = files.clone();
                async move { files.backend.cancel(&one.name, &one.id).await }
            });
            gone.buffer_unordered(8).try_fold(0, async |count, ()| Ok(count + 1)).await
        }
    }

    pub(crate) fn full(&self, name: &str) -> Result<String> {
        check(name)?;
        let name = format!("{}{name}", self.prefix);
        check(&name)?;
        Ok(name)
    }

    pub(crate) fn full_prefix(&self, prefix: &str) -> Result<String> {
        check_prefix(prefix)?;
        Ok(format!("{}{prefix}", self.prefix))
    }

    /// Names as they are seen from here.
    pub(crate) fn short<'a>(&self, name: &'a str) -> Cow<'a, str> {
        name.strip_prefix(&*self.prefix).unwrap_or(name).into()
    }

    pub(crate) fn own(&self, mut info: Info) -> Info {
        if !self.prefix.is_empty() {
            info.name = self.short(&info.name).into_owned();
        }
        info
    }

    pub(crate) async fn read(&self, name: &str, ask: &Ask) -> Result<File> {
        let name = self.full(name)?;
        let mut file = self.backend.read(&name, ask).await?;
        file.info = self.own(file.info);
        Ok(file)
    }
}

impl fmt::Debug for Storage {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "Storage({:?})", &*self.prefix)
    }
}
