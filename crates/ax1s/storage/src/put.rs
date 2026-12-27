//! Writing a file.

use crate::{File, How, Info, Storage, file::sum, name::content_type, writer::Writer};
use ax1s_core::{Error, IntoSize, Result};
use bytes::Bytes;
use futures_util::{Stream, StreamExt, stream::BoxStream};
use std::{fmt, future::IntoFuture, path::Path, pin::Pin};
use tokio_util::io::ReaderStream;

/// What a file is made of: bytes, text, a [`File`] from another storage, the `Body` of a request,
/// or any stream.
pub struct Data(pub(crate) Kind);

pub(crate) enum Kind {
    Bytes(Bytes),
    Stream(BoxStream<'static, Result<Bytes>>),
}

impl Data {
    /// Pieces that come one after the other, of any size together.
    pub fn stream<T: Into<Bytes>, E: Into<Error>>(
        pieces: impl Stream<Item = Result<T, E>> + Send + 'static,
    ) -> Self {
        let pieces = pieces.map(|piece| piece.map(Into::into).map_err(Into::into));
        Self(Kind::Stream(pieces.boxed()))
    }

    /// A file on this computer.
    pub async fn file(path: impl AsRef<Path>) -> Result<Self> {
        let file = tokio::fs::File::open(path).await?;
        Ok(Self::stream(ReaderStream::with_capacity(file, 256 << 10)))
    }
}

macro_rules! from {
    ($($type:ty)*) => {$(
        impl From<$type> for Data {
            fn from(bytes: $type) -> Self {
                Self(Kind::Bytes(bytes.into()))
            }
        }
    )*};
}

from!(Bytes Vec<u8> String &'static str &'static [u8]);

impl From<File> for Data {
    fn from(file: File) -> Self {
        Self(Kind::Stream(file.boxed()))
    }
}

#[cfg(feature = "http")]
impl From<ax1s_http::Body> for Data {
    fn from(body: ax1s_http::Body) -> Self {
        Self(Kind::Stream(
            futures_util::stream::unfold(body, async |mut body| Some((body.next().await?, body)))
                .boxed(),
        ))
    }
}

impl fmt::Debug for Data {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match &self.0 {
            Kind::Bytes(bytes) => write!(f, "Data({} bytes)", bytes.len()),
            Kind::Stream(_) => f.write_str("Data(stream)"),
        }
    }
}

/// How a file is written, said in the same words everywhere.
macro_rules! how {
    ($type:ty) => {
        impl $type {
            /// What it is: `image/jpeg`. Without this, its name decides.
            pub fn content_type(mut self, text: impl Into<String>) -> Self {
                self.how.content_type = Some(text.into());
                self
            }

            /// How long browsers, and the servers in between, may keep it without asking again.
            #[track_caller]
            pub fn cache(self, time: impl ax1s_core::IntoDuration) -> Self {
                let seconds = time.into_duration().as_secs();
                self.cache_control(format!("public, max-age={seconds}"))
            }

            /// The same in the words of HTTP: `private, no-store`.
            pub fn cache_control(mut self, text: impl Into<String>) -> Self {
                self.how.cache_control = Some(text.into());
                self
            }

            /// Something of your own to keep beside it. Names are letters, digits and `-`, and
            /// all of it together has 2 KB.
            pub fn metadata(mut self, name: impl Into<String>, value: impl Into<String>) -> Self {
                self.how.metadata.insert(name.into(), value.into());
                self
            }
        }
    };
}
pub(crate) use how;

/// Refuses what no header can say.
pub(crate) fn checked(mut how: How, name: &str) -> Result<How> {
    let plain = |text: &Option<String>| {
        text.as_ref().is_none_or(|text| text.bytes().all(|byte| (32..127).contains(&byte)))
    };
    if !plain(&how.content_type) || !plain(&how.cache_control) {
        return Err(Error::invalid("The content type has a character in it that it cannot have."));
    }
    let mut size = 0;
    for (name, value) in &how.metadata {
        let good = |byte: u8| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-';
        // This beginning is ours.
        if name.is_empty() || !name.bytes().all(good) || name.starts_with("ax1s-") {
            return Err(Error::invalid("Names of metadata are small letters, digits and \"-\"."));
        }
        if value.chars().any(char::is_control) || value.trim() != value {
            return Err(Error::invalid("Metadata is one line, without spaces around it."));
        }
        size += name.len() + value.len();
    }
    if size > 2048 {
        return Err(Error::too_large("There can be 2 KB of metadata."));
    }
    if how.content_type.is_none() {
        how.content_type = Some(content_type(name).unwrap_or("application/octet-stream").into());
    }
    Ok(how)
}

/// From here on, bytes go in parts too.
const LARGE: usize = 32 << 20;

/// A file to be written, once it is awaited. See [`Storage::put`].
#[must_use = "it is only written with `.await`"]
#[derive(Debug)]
pub struct Put {
    files: Storage,
    name: String,
    data: Data,
    how: How,
    limit: u64,
    part_size: Option<usize>,
}

how!(Put);

impl Put {
    pub(crate) fn new(files: &Storage, name: String, data: Data) -> Self {
        let (files, how) = (files.clone(), How::default());
        Self { files, name, data, how, limit: u64::MAX, part_size: None }
    }

    /// Only when there is no file with this name: otherwise it is the error `exists`.
    pub fn only_new(mut self) -> Self {
        self.how.only_new = true;
        self
    }

    /// Only when the file there still has this etag: otherwise it is the error `changed`.
    pub fn only_if(mut self, etag: impl Into<String>) -> Self {
        self.how.only_if = Some(etag.into());
        self
    }

    /// The most it can have. One byte more, and nothing is written.
    #[track_caller]
    pub fn limit(mut self, most: impl IntoSize) -> Self {
        self.limit = most.into_size() as u64;
        self
    }

    /// How large the parts of a large file are: 8 MB without this, which is enough for 80 GB.
    #[track_caller]
    pub fn part_size(mut self, size: impl IntoSize) -> Self {
        self.part_size = Some(size.into_size());
        self
    }

    async fn go(self) -> Result<Info> {
        let Self { files, name, data, how, limit, part_size } = self;
        if let Kind::Bytes(bytes) = &data.0
            && bytes.len() < LARGE
        {
            if bytes.len() as u64 > limit {
                return Err(too_large());
            }
            return write(&files, &name, bytes.clone(), how).await;
        }
        let mut writer = Writer::new(&files, name).how(how).limit_to(limit);
        if let Some(size) = part_size {
            writer = writer.part_size(size);
        }
        match data.0 {
            Kind::Bytes(bytes) => writer.push(bytes).await?,
            Kind::Stream(mut pieces) => {
                while let Some(piece) = pieces.next().await {
                    writer.push(piece?).await?;
                }
            }
        }
        writer.finish().await
    }
}

/// Writes it in one piece.
pub(crate) async fn write(files: &Storage, name: &str, bytes: Bytes, how: How) -> Result<Info> {
    let full = files.full(name)?;
    let mut how = checked(how, name)?;
    how.sha256 = Some(sum(&bytes).await?);
    Ok(files.own(files.backend.put(&full, bytes, &how).await?))
}

pub(crate) fn too_large() -> Error {
    Error::too_large("The file is larger than what is taken here.")
}

impl IntoFuture for Put {
    type Output = Result<Info>;
    type IntoFuture = Pin<Box<dyn Future<Output = Result<Info>> + Send>>;

    fn into_future(self) -> Self::IntoFuture {
        Box::pin(self.go())
    }
}
