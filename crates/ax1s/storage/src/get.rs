//! Reading a file.

use crate::{File, Storage, backend::Ask};
use ax1s_core::{ByteRange, IntoSize, Result};
use bytes::Bytes;
use std::{future::IntoFuture, pin::Pin};

type Later<T> = Pin<Box<dyn Future<Output = Result<T>> + Send>>;

/// A file to be read whole, once it is awaited. See [`Storage::get`].
#[must_use = "it is only read with `.await`"]
#[derive(Debug)]
pub struct Get {
    open: Open,
    limit: usize,
}

/// A file to be opened, once it is awaited. See [`Storage::open`].
#[must_use = "it is only opened with `.await`"]
#[derive(Debug)]
pub struct Open {
    files: Storage,
    name: String,
    ask: Ask,
}

impl Get {
    pub(crate) fn new(files: &Storage, name: String) -> Self {
        Self { open: Open::new(files, name), limit: 64 << 20 }
    }

    /// The most that is taken into memory: 64 MB without this.
    #[track_caller]
    pub fn limit(mut self, most: impl IntoSize) -> Self {
        self.limit = most.into_size();
        self
    }

    /// Only these bytes: `0..100`, `100..`, or `ByteRange::Last(100)`.
    pub fn range(mut self, range: impl Into<ByteRange>) -> Self {
        self.open = self.open.range(range);
        self
    }
}

impl Open {
    pub(crate) fn new(files: &Storage, name: String) -> Self {
        Self { files: files.clone(), name, ask: Ask::default() }
    }

    /// Only these bytes: `0..100`, `100..`, or `ByteRange::Last(100)`.
    pub fn range(mut self, range: impl Into<ByteRange>) -> Self {
        self.ask.range = Some(range.into());
        self
    }

    /// Only when it still has this etag: otherwise it is the error `changed`.
    pub fn only_if(mut self, etag: impl Into<String>) -> Self {
        self.ask.only_if = Some(etag.into());
        self
    }
}

impl IntoFuture for Get {
    type Output = Result<Bytes>;
    type IntoFuture = Later<Bytes>;

    fn into_future(self) -> Later<Bytes> {
        Box::pin(async move { self.open.await?.bytes(self.limit).await })
    }
}

impl IntoFuture for Open {
    type Output = Result<File>;
    type IntoFuture = Later<File>;

    fn into_future(self) -> Later<File> {
        Box::pin(async move { self.files.read(&self.name, &self.ask).await })
    }
}
