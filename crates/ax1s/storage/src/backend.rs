//! What a place for files must be able to do. Write one to keep them somewhere else.

use crate::File;
use ax1s_core::{ByteRange, Error, Result};
use bytes::Bytes;
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    pin::Pin,
    time::{Duration, SystemTime},
};

/// What the functions of a [`Backend`] give: `Box::pin(async move { … })`.
pub type Answer<'a, T = ()> = Pin<Box<dyn Future<Output = Result<T>> + Send + 'a>>;

/// What is known about a file.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[non_exhaustive]
pub struct Info {
    /// Its name: `photos/cat.jpg`.
    pub name: String,
    /// How many bytes it has.
    pub size: u64,
    /// Another one whenever the file is another one. Without quotes.
    pub etag: String,
    /// When it was written.
    pub modified: SystemTime,
    /// `image/jpeg`. A list does not say it.
    pub content_type: Option<String>,
    /// How long browsers keep it. A list does not say it.
    pub cache_control: Option<String>,
    /// What you wrote beside it. A list does not say it.
    pub metadata: BTreeMap<String, String>,
    /// The SHA-256 of the whole, in hex, when it was written in one piece.
    pub sha256: Option<String>,
}

impl Info {
    /// A file, as far as every place knows it.
    pub fn new(name: impl Into<String>, size: u64, etag: impl Into<String>) -> Self {
        Self {
            name: name.into(),
            size,
            etag: etag.into(),
            modified: SystemTime::now(),
            content_type: None,
            cache_control: None,
            metadata: BTreeMap::new(),
            sha256: None,
        }
    }

    pub(crate) fn with(mut self, how: &How) -> Self {
        self.content_type.clone_from(&how.content_type);
        self.cache_control.clone_from(&how.cache_control);
        self.metadata.clone_from(&how.metadata);
        self.sha256.clone_from(&how.sha256);
        self
    }
}

/// How a file is written.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct How {
    /// `image/jpeg`
    pub content_type: Option<String>,
    /// `public, max-age=3600`
    pub cache_control: Option<String>,
    /// What stands beside it.
    pub metadata: BTreeMap<String, String>,
    /// The SHA-256 in hex, when all of it is known. To be kept, and given back with [`Info`].
    pub sha256: Option<String>,
    /// Refuse with [`exists`] when there is one already.
    pub only_new: bool,
    /// Refuse with [`changed`] when the file there does not have this etag.
    pub only_if: Option<String>,
}

/// What of a file is wanted.
#[derive(Debug, Clone, Default)]
pub struct Ask {
    /// Only this part. Refuse with [`bad_range`] when the file is shorter.
    pub range: Option<ByteRange>,
    /// Refuse with [`changed`] when it does not have this etag.
    pub only_if: Option<String>,
    /// Refuse with [`not_modified`] when it still has this etag.
    pub unless: Option<String>,
}

/// Which files to list.
#[derive(Debug, Clone, Default)]
pub struct Listing {
    /// What their names begin with.
    pub prefix: String,
    /// Give what stands before the next `/` once, in place of all that is in it.
    pub folders: bool,
    /// The `next` of the page before.
    pub after: Option<String>,
    /// How many files and folders together, at most.
    pub limit: usize,
}

/// Some of the files, in the order of their names.
#[derive(Debug, Clone, Default, Serialize)]
pub struct Page {
    /// The files.
    pub files: Vec<Info>,
    /// The folders, each with a `/` at the end.
    pub folders: Vec<String>,
    /// Where the next page begins, when there is one.
    pub next: Option<String>,
}

/// A part of a file that is uploaded in parts.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Part {
    /// Counted from 1.
    pub number: u32,
    /// How many bytes it has.
    pub size: u64,
    /// What the place says it is.
    pub etag: String,
}

/// An upload that was begun and never finished.
#[derive(Debug, Clone)]
pub struct Unfinished {
    /// What the file was going to be called.
    pub name: String,
    /// The upload.
    pub id: String,
    /// When it began.
    pub started: SystemTime,
}

/// A link to be signed.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Sign {
    /// The file.
    pub name: String,
    /// For how long it works.
    pub time: Duration,
    /// What can be done with it.
    pub to: To,
}

/// What can be done with a link.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub enum To {
    /// Read the file.
    Read {
        /// Save it under this name, and do not show it.
        download: Option<String>,
        /// Say that it is this, whatever was said when it was written.
        #[serde(default)]
        content_type: Option<String>,
    },
    /// Write the file, with exactly this many bytes.
    Write {
        /// How many.
        size: u64,
        /// And how.
        how: How,
    },
    /// Write a part of it.
    Part {
        /// The upload.
        id: String,
        /// Counted from 1.
        number: u32,
        /// How many bytes.
        size: u64,
    },
}

/// A signed link, and what has to be sent with it.
#[derive(Debug, Clone, Default)]
pub struct Signed {
    /// The link.
    pub url: String,
    /// These headers, exactly.
    pub headers: BTreeMap<String, String>,
}

/// A place for files, for [`Storage::custom`](crate::Storage::custom).
///
/// Names were checked before they get here: parts between single `/`, none of them `.` or `..`.
/// Without the part about parts, files can be as large as one part, which is 8 MB.
pub trait Backend: Send + Sync + 'static {
    /// Writes a whole file, or nothing at all: nobody may ever read half of it.
    fn put<'a>(&'a self, name: &'a str, bytes: Bytes, how: &'a How) -> Answer<'a, Info>;

    /// Opens a file. When there is none: [`missing`].
    fn read<'a>(&'a self, name: &'a str, ask: &'a Ask) -> Answer<'a, File>;

    /// What is known about it. When there is none: [`missing`].
    fn info<'a>(&'a self, name: &'a str) -> Answer<'a, Info>;

    /// Removes these, up to a thousand. One that does not exist is no error.
    fn remove<'a>(&'a self, names: &'a [String]) -> Answer<'a>;

    /// Copies a file, with all that is known about it.
    fn copy<'a>(&'a self, from: &'a str, to: &'a str, only_new: bool) -> Answer<'a>;

    /// Some of the files.
    fn list<'a>(&'a self, listing: &'a Listing) -> Answer<'a, Page>;

    /// Begins a file in parts, and gives the id of the upload. All parts have this size, but the
    /// last.
    fn start<'a>(&'a self, _name: &'a str, _how: &'a How, _part_size: u64) -> Answer<'a, String> {
        no_parts()
    }

    /// Writes a part. They come in any order, several at once, and one can come again.
    fn part<'a>(&'a self, _: &'a str, _id: &'a str, _number: u32, _: Bytes) -> Answer<'a, Part> {
        no_parts()
    }

    /// The parts that are there, in their order.
    fn parts<'a>(&'a self, _name: &'a str, _id: &'a str) -> Answer<'a, Vec<Part>> {
        no_parts()
    }

    /// Makes the parts a file. Of `how`, only `only_new` and `only_if` count here.
    fn finish<'a>(
        &'a self,
        _name: &'a str,
        _id: &'a str,
        _parts: &'a [Part],
        _how: &'a How,
    ) -> Answer<'a, Info> {
        no_parts()
    }

    /// Forgets an upload and its parts. One that does not exist is no error.
    fn cancel<'a>(&'a self, _name: &'a str, _id: &'a str) -> Answer<'a> {
        Box::pin(async { Ok(()) })
    }

    /// Uploads under this prefix that were never finished.
    fn unfinished<'a>(&'a self, _prefix: &'a str) -> Answer<'a, Vec<Unfinished>> {
        Box::pin(async { Ok(Vec::new()) })
    }

    /// A link that the place itself understands. Without one, the app answers the links: see
    /// [`Storage::links`](crate::Storage::links).
    fn sign<'a>(&'a self, _: &'a Sign) -> Answer<'a, Option<Signed>> {
        Box::pin(async { Ok(None) })
    }
}

fn no_parts<'a, T>() -> Answer<'a, T> {
    Box::pin(async { Err(Error::internal("This storage does not take files in parts.")) })
}

/// The file is not there: 404, `not_found`.
pub fn missing() -> Error {
    Error::not_found("There is no such file.")
}

/// There is one already: 409, `exists`.
pub fn exists() -> Error {
    Error::conflict("There is a file with this name already.").code("exists")
}

/// It is not the one that you know: 409, `changed`.
pub fn changed() -> Error {
    Error::conflict("The file was changed in the meantime.").code("changed")
}

/// It is still the one that you know: `not_modified`.
pub fn not_modified() -> Error {
    Error::conflict("The file is still the same.").code("not_modified")
}

/// It has no such part: 400, `bad_range`.
pub fn bad_range() -> Error {
    Error::invalid("The file is shorter than that.").code("bad_range")
}
