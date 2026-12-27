//! A file that is open, and comes in pieces.

use crate::Info;
use ax1s_core::{Error, IntoSize, Result};
use bytes::{Bytes, BytesMut};
use futures_util::{Stream, StreamExt, stream};
use ring::digest;
use std::{
    fmt,
    ops::Range,
    path::Path,
    pin::Pin,
    task::{Context, Poll},
};
use tokio::io::AsyncWriteExt;

type Pieces = Pin<Box<dyn Stream<Item = Result<Bytes>> + Send>>;

/// A file that is open. It comes in pieces, so its size does not matter.
///
/// ```
/// # use ax1s_storage::Storage;
/// # tokio::runtime::Runtime::new()?.block_on(async {
/// # let files = Storage::memory();
/// # files.put("film.mp4", "a film").await?;
/// let mut film = files.open("film.mp4").await?;
/// println!("{} bytes", film.info.size);
///
/// while let Some(piece) = film.next().await {
///     let piece = piece?;
/// }
/// # ax1s_core::Result::<()>::Ok(())
/// # })?;
/// # ax1s_core::Result::<()>::Ok(())
/// ```
///
/// The end is an error when bytes are missing, or when they are not the ones that were written.
pub struct File {
    /// What is known about it.
    pub info: Info,
    /// Which bytes of it come.
    pub range: Range<u64>,
    pieces: Pieces,
    left: u64,
    /// Counts along when there is something to compare with.
    sum: Option<digest::Context>,
    over: bool,
}

impl File {
    /// For a [`Backend`](crate::Backend): these bytes of a file.
    pub fn new(
        info: Info,
        range: Range<u64>,
        pieces: impl Stream<Item = Result<Bytes>> + Send + 'static,
    ) -> Self {
        let whole = range == (0..info.size) && info.sha256.is_some();
        Self {
            left: range.end - range.start,
            sum: whole.then(|| digest::Context::new(&digest::SHA256)),
            pieces: Box::pin(pieces),
            over: false,
            info,
            range,
        }
    }

    /// The same, when the bytes are there already.
    pub fn of_bytes(info: Info, range: Range<u64>, bytes: Bytes) -> Self {
        Self::new(info, range, stream::iter([Ok(bytes)]))
    }

    /// The next piece, or `None` at the end.
    pub async fn next(&mut self) -> Option<Result<Bytes>> {
        StreamExt::next(self).await
    }

    /// All that comes, if it is not more than this.
    pub async fn bytes(mut self, most: impl IntoSize) -> Result<Bytes> {
        if self.left > most.into_size() as u64 {
            return Err(Error::too_large("The file is larger than what is taken here."));
        }
        let Some(first) = self.next().await.transpose()? else {
            return Ok(Bytes::new());
        };
        // Small files come in one piece, and are not copied.
        let Some(second) = self.next().await.transpose()? else {
            return Ok(first);
        };
        let mut all = BytesMut::with_capacity(first.len() + second.len() + self.left as usize);
        all.extend_from_slice(&first);
        all.extend_from_slice(&second);
        while let Some(piece) = self.next().await {
            all.extend_from_slice(&piece?);
        }
        Ok(all.freeze())
    }

    /// Writes all that comes to a file on this computer, in place of what is there.
    pub async fn save(mut self, path: impl AsRef<Path>) -> Result {
        let mut file = tokio::fs::File::create(path).await?;
        while let Some(piece) = self.next().await {
            file.write_all(&piece?).await?;
        }
        Ok(file.flush().await?)
    }

    fn end(&mut self) -> Result {
        if self.left > 0 {
            return Err(Error::unavailable("The file ended too early.").code("cut_off"));
        }
        let same = match self.sum.take() {
            Some(sum) => self.info.sha256.as_deref() == Some(&hex(sum.finish().as_ref())),
            None => true,
        };
        if same {
            return Ok(());
        }
        Err(Error::internal(format!("{} is not what was written.", self.info.name)).code("damaged"))
    }
}

impl Stream for File {
    type Item = Result<Bytes>;

    fn poll_next(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Option<Result<Bytes>>> {
        if self.over {
            return Poll::Ready(None);
        }
        let piece = std::task::ready!(self.pieces.as_mut().poll_next(cx));
        Poll::Ready(match piece {
            Some(Ok(mut piece)) => {
                piece.truncate(usize::try_from(self.left).unwrap_or(usize::MAX));
                self.left -= piece.len() as u64;
                if let Some(sum) = &mut self.sum {
                    sum.update(&piece);
                }
                Some(Ok(piece))
            }
            Some(Err(error)) => {
                self.over = true;
                Some(Err(error))
            }
            None => {
                self.over = true;
                self.end().err().map(Err)
            }
        })
    }
}

impl fmt::Debug for File {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("File").field("info", &self.info).field("range", &self.range).finish()
    }
}

pub(crate) fn hex(bytes: &[u8]) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    let digit = |n: u8| char::from(DIGITS[usize::from(n)]);
    bytes.iter().flat_map(|byte| [digit(byte >> 4), digit(byte & 15)]).collect()
}

pub(crate) fn sha256(bytes: &[u8]) -> String {
    hex(digest::digest(&digest::SHA256, bytes).as_ref())
}

/// The same, out of the way of everything else when it takes a while.
pub(crate) async fn sum(bytes: &Bytes) -> Result<String> {
    if bytes.len() < 256 << 10 {
        return Ok(sha256(bytes));
    }
    let bytes = bytes.clone();
    Ok(tokio::task::spawn_blocking(move || sha256(&bytes)).await?)
}
