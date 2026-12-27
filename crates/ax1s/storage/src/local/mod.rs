//! Files in a folder on this computer.
//!
//! A file is a plain file with its own name. What is known about it is under `.ax1s`, with the
//! size, time and number of the file that it belongs to: when someone else wrote the file, that
//! does not match, and is not used.

mod list;
mod parts;
mod place;

use crate::{
    Backend, File, How, Info, Page, Part, Unfinished,
    backend::{Answer, Ask, Listing, exists, missing},
    file::sha256,
    memory::{allowed, wanted},
};
use ax1s_core::{Error, Result};
use bytes::Bytes;
use parking_lot::RwLock;
use place::{Place, Stamp, io, remove};
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    fs,
    io::{Read, Seek, SeekFrom, Write},
    path::PathBuf,
    sync::Arc,
    time::SystemTime,
};
use tokio::io::AsyncReadExt;
use tokio_util::io::ReaderStream;

/// A folder for files. See [`Storage::local`](crate::Storage::local).
///
/// ```no_run
/// use ax1s_storage::{Local, Storage};
///
/// let files = Storage::local(Local::new("./files").quick())?;
/// # ax1s_core::Result::<()>::Ok(())
/// ```
#[derive(Debug, Clone)]
pub struct Local {
    folder: PathBuf,
    sure: bool,
}

impl Local {
    /// This folder. It is made when it does not exist.
    pub fn new(folder: impl Into<PathBuf>) -> Self {
        Self { folder: folder.into(), sure: true }
    }

    /// Does not wait until the disk has a file. Much faster, and when the power goes, the files of
    /// the last seconds can be lost.
    pub fn quick(mut self) -> Self {
        self.sure = false;
        self
    }

    pub(crate) fn open(self) -> Result<Folder> {
        fs::create_dir_all(&self.folder)?;
        let place = Place::new(self.folder.canonicalize()?, self.sure);
        let locks = std::iter::repeat_with(RwLock::default).take(64).collect();
        Ok(Folder(Arc::new(Inner { place, locks })))
    }
}

impl<P: Into<PathBuf>> From<P> for Local {
    fn from(folder: P) -> Self {
        Self::new(folder)
    }
}

#[derive(Clone)]
pub(crate) struct Folder(Arc<Inner>);

struct Inner {
    place: Place,
    /// A file and what is known about it change together, for everyone in this program.
    locks: Vec<RwLock<()>>,
}

/// What is known about a file, beside the file.
#[derive(Serialize, Deserialize)]
struct Known {
    stamp: Stamp,
    etag: String,
    content_type: Option<String>,
    cache_control: Option<String>,
    metadata: BTreeMap<String, String>,
    sha256: Option<String>,
}

/// Up to this, a file is read at once.
const SMALL: u64 = 256 << 10;

impl Inner {
    fn lock(&self, name: &str) -> &RwLock<()> {
        let sum = name.bytes().fold(5381u32, |sum, byte| sum.wrapping_mul(33) ^ u32::from(byte));
        &self.locks[sum as usize % self.locks.len()]
    }

    /// Without the lock: whoever calls has it.
    fn known(&self, name: &str) -> Result<Info> {
        let (path, meta) = self.place.find(name)?.ok_or_else(missing)?;
        let stamp = Stamp::of(&meta);
        let known = fs::read(self.place.about(name)).ok();
        let known = known.and_then(|text| serde_json::from_slice::<Known>(&text).ok());
        let mut info = Info::new(name, meta.len(), "");
        info.modified = meta.modified().unwrap_or(SystemTime::UNIX_EPOCH);
        match known.filter(|known| known.stamp == stamp) {
            Some(known) => {
                info.etag = known.etag;
                info.content_type = known.content_type;
                info.cache_control = known.cache_control;
                info.metadata = known.metadata;
                info.sha256 = known.sha256;
            }
            None => {
                info.etag = sha256(format!("{stamp:?}").as_bytes())[..32].into();
                let path = path.to_string_lossy();
                let kind = crate::name::content_type(&path).unwrap_or("application/octet-stream");
                info.content_type = Some(kind.into());
            }
        }
        Ok(info)
    }

    fn info(&self, name: &str) -> Result<Info> {
        let _lock = self.lock(name).read();
        self.known(name)
    }

    /// Makes a finished file the one with this name.
    fn place(&self, name: &str, temp: Temp, etag: String, how: &How) -> Result<Info> {
        if self.place.sure {
            io(fs::File::open(&temp.0).and_then(|file| file.sync_all()))?;
        }
        let meta = io(fs::metadata(&temp.0))?;
        let known = Known {
            stamp: Stamp::of(&meta),
            etag: etag.clone(),
            content_type: how.content_type.clone(),
            cache_control: how.cache_control.clone(),
            metadata: how.metadata.clone(),
            sha256: how.sha256.clone(),
        };
        let about = Temp(self.place.temp());
        io(fs::write(&about.0, serde_json::to_vec(&known)?))?;

        let _lock = self.lock(name).write();
        if how.only_new || how.only_if.is_some() {
            let there = match self.known(name) {
                Ok(info) => Some(info),
                Err(error) if error.status() == 404 => None,
                Err(error) => return Err(error),
            };
            allowed(there.as_ref(), how)?;
        }
        self.place.settle(name, &temp.0, how.only_new)?;
        io(self.place.put_about(name, &about.0))?;
        let mut info = Info::new(name, meta.len(), etag).with(how);
        info.modified = meta.modified().unwrap_or(info.modified);
        Ok(info)
    }

    fn put(&self, name: &str, bytes: &[u8], how: &How) -> Result<Info> {
        self.place.find(name)?; // A name that leads elsewhere is refused before anything is written.
        let temp = Temp(self.place.temp());
        io(fs::File::create_new(&temp.0).and_then(|mut file| file.write_all(bytes)))?;
        let sum = how.sha256.clone().unwrap_or_else(|| sha256(bytes));
        self.place(name, temp, sum[..32].into(), how)
    }

    fn read(&self, name: &str, ask: &Ask) -> Result<Opened> {
        let lock = self.lock(name).read();
        let info = self.known(name)?;
        let range = wanted(&info, ask)?;
        let (path, _) = self.place.find(name)?.ok_or_else(missing)?;
        let mut file = io(fs::File::open(path))?;
        drop(lock);
        if range.start > 0 {
            io(file.seek(SeekFrom::Start(range.start)))?;
        }
        let long = range.end - range.start;
        if long > SMALL {
            return Ok(Opened::Large(info, range, file));
        }
        let mut bytes = Vec::with_capacity(long as usize);
        io(file.take(long).read_to_end(&mut bytes))?;
        Ok(Opened::Small(Box::new(File::of_bytes(info, range, bytes.into()))))
    }

    fn copy(&self, from: &str, to: &str, only_new: bool) -> Result {
        self.place.find(to)?;
        let temp = Temp(self.place.temp());
        let info = {
            let _lock = self.lock(from).read();
            let info = self.known(from)?;
            let (path, _) = self.place.find(from)?.ok_or_else(missing)?;
            io(fs::copy(path, &temp.0))?;
            info
        };
        let file = io(fs::File::options().write(true).open(&temp.0))?;
        io(file.set_modified(SystemTime::now()))?;
        let how = How {
            content_type: info.content_type,
            cache_control: info.cache_control,
            metadata: info.metadata,
            sha256: info.sha256,
            only_new,
            only_if: None,
        };
        self.place(to, temp, info.etag, &how).map(|_| ())
    }

    fn remove(&self, names: &[String]) -> Result {
        for name in names {
            let _lock = self.lock(name).write();
            if let Some((path, _)) = self.place.find(name)? {
                remove(&path)?;
                remove(&self.place.about(name))?;
                self.place.tidy(name);
            }
        }
        Ok(())
    }
}

enum Opened {
    Small(Box<File>),
    Large(Info, std::ops::Range<u64>, fs::File),
}

/// A file that nobody sees yet, and that goes when nothing becomes of it.
struct Temp(PathBuf);

impl Drop for Temp {
    fn drop(&mut self) {
        // Most often it has its place by now.
        let _ = fs::remove_file(&self.0);
    }
}

impl Folder {
    /// The disk can take its time, so it gets threads of its own.
    fn run<'a, T: Send + 'static>(
        &self,
        work: impl FnOnce(&Inner) -> Result<T> + Send + 'static,
    ) -> Answer<'a, T> {
        let inner = self.0.clone();
        Box::pin(async move { tokio::task::spawn_blocking(move || work(&inner)).await? })
    }
}

impl Backend for Folder {
    fn put<'a>(&'a self, name: &'a str, bytes: Bytes, how: &'a How) -> Answer<'a, Info> {
        let (name, how) = (name.to_owned(), how.clone());
        self.run(move |folder| folder.put(&name, &bytes, &how))
    }

    fn read<'a>(&'a self, name: &'a str, ask: &'a Ask) -> Answer<'a, File> {
        Box::pin(async move {
            let (name, ask) = (name.to_owned(), ask.clone());
            Ok(match self.run(move |folder| folder.read(&name, &ask)).await? {
                Opened::Small(file) => *file,
                Opened::Large(info, range, file) => {
                    let file = tokio::fs::File::from_std(file).take(range.end - range.start);
                    let pieces = ReaderStream::with_capacity(file, SMALL as usize);
                    let pieces = futures_util::TryStreamExt::map_err(pieces, Error::from);
                    File::new(info, range, pieces)
                }
            })
        })
    }

    fn info<'a>(&'a self, name: &'a str) -> Answer<'a, Info> {
        let name = name.to_owned();
        self.run(move |folder| folder.info(&name))
    }

    fn remove<'a>(&'a self, names: &'a [String]) -> Answer<'a> {
        let names = names.to_vec();
        self.run(move |folder| folder.remove(&names))
    }

    fn copy<'a>(&'a self, from: &'a str, to: &'a str, only_new: bool) -> Answer<'a> {
        let (from, to) = (from.to_owned(), to.to_owned());
        self.run(move |folder| folder.copy(&from, &to, only_new))
    }

    fn list<'a>(&'a self, listing: &'a Listing) -> Answer<'a, Page> {
        let listing = listing.clone();
        self.run(move |folder| folder.list(&listing))
    }

    fn start<'a>(&'a self, name: &'a str, how: &'a How, part_size: u64) -> Answer<'a, String> {
        let (name, how) = (name.to_owned(), how.clone());
        self.run(move |folder| folder.start(name, how, part_size))
    }

    fn part<'a>(&'a self, name: &'a str, id: &'a str, number: u32, b: Bytes) -> Answer<'a, Part> {
        let (name, id) = (name.to_owned(), id.to_owned());
        self.run(move |folder| folder.part(&name, &id, number, &b))
    }

    fn parts<'a>(&'a self, name: &'a str, id: &'a str) -> Answer<'a, Vec<Part>> {
        let (name, id) = (name.to_owned(), id.to_owned());
        self.run(move |folder| folder.parts(&name, &id))
    }

    fn finish<'a>(
        &'a self,
        name: &'a str,
        id: &'a str,
        parts: &'a [Part],
        how: &'a How,
    ) -> Answer<'a, Info> {
        let (name, id, parts, how) = (name.to_owned(), id.to_owned(), parts.to_vec(), how.clone());
        self.run(move |folder| folder.finish(&name, &id, &parts, how))
    }

    fn cancel<'a>(&'a self, name: &'a str, id: &'a str) -> Answer<'a> {
        let (name, id) = (name.to_owned(), id.to_owned());
        self.run(move |folder| folder.cancel(&name, &id))
    }

    fn unfinished<'a>(&'a self, prefix: &'a str) -> Answer<'a, Vec<Unfinished>> {
        let prefix = prefix.to_owned();
        self.run(move |folder| folder.unfinished(&prefix))
    }
}

/// For [`Place::settle`].
pub(crate) fn taken() -> Error {
    exists()
}
