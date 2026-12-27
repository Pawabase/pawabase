//! The body of a request or an answer: nothing, bytes, or a stream of them.

use ax1s_core::{Error, IntoSize, Result};
use bytes::{Bytes, BytesMut};
use futures_core::Stream;
use futures_util::{StreamExt, stream::BoxStream};
use http_body::{Frame, SizeHint};
use hyper::body::Incoming;
use parking_lot::Mutex;
use std::{
    fmt,
    future::poll_fn,
    pin::Pin,
    task::{Context, Poll, ready},
};

/// The body of a request or an answer.
///
/// As an argument of a handler it is the body as it comes in, a piece at a time:
///
/// ```
/// use ax1s_http::{Body, Result};
///
/// async fn count(mut body: Body) -> Result<String> {
///     let mut size = 0;
///     while let Some(piece) = body.next().await {
///         size += piece?.len();
///     }
///     Ok(format!("{size} bytes"))
/// }
/// ```
#[derive(Default)]
pub struct Body(Kind);

#[derive(Default)]
enum Kind {
    #[default]
    Empty,
    Full(Bytes),
    /// From the network, and how many bytes may still come. The locks are never waited for: they
    /// only make a `&Request` something that can be kept across an `await`.
    Incoming(Mutex<Incoming>, usize),
    Stream(Mutex<BoxStream<'static, Result<Bytes>>>),
    Other(Mutex<Pin<Box<dyn http_body::Body<Data = Bytes, Error = Error> + Send>>>, usize),
}

impl Body {
    /// No body.
    pub const fn empty() -> Self {
        Self(Kind::Empty)
    }

    /// A body that is sent while it is made.
    pub fn stream<S, T, E>(stream: S) -> Self
    where
        S: Stream<Item = Result<T, E>> + Send + 'static,
        T: Into<Bytes>,
        E: Into<Error>,
    {
        let stream = stream.map(|piece| piece.map(Into::into).map_err(Into::into));
        Self(Kind::Stream(Mutex::new(stream.boxed())))
    }

    /// The body of another library.
    pub fn new(body: impl http_body::Body<Data = Bytes, Error = Error> + Send + 'static) -> Self {
        Self(Kind::Other(Mutex::new(Box::pin(body)), usize::MAX))
    }

    /// The same body, which ends when this happens.
    pub(crate) fn until(mut self, end: impl Future<Output = ()> + Send + 'static) -> Self {
        let mut end = Box::pin(end);
        Self::stream(futures_util::stream::poll_fn(move |cx| {
            if end.as_mut().poll(cx).is_ready() {
                return Poll::Ready(None);
            }
            loop {
                match ready!(http_body::Body::poll_frame(Pin::new(&mut self), cx)) {
                    Some(Ok(frame)) => match frame.into_data() {
                        Ok(data) => return Poll::Ready(Some(Ok::<_, Error>(data))),
                        Err(_) => continue,
                    },
                    Some(Err(error)) => return Poll::Ready(Some(Err(error))),
                    None => return Poll::Ready(None),
                }
            }
        }))
    }

    pub(crate) fn incoming(body: Incoming, most: usize) -> Self {
        if http_body::Body::is_end_stream(&body) {
            return Self::empty();
        }
        Self(Kind::Incoming(Mutex::new(body), most))
    }

    /// Takes this much, whatever `max_body` of the app says: for a route that takes files. Say it
    /// before reading.
    pub fn limit(mut self, most: impl IntoSize) -> Self {
        let most = most.into_size();
        match &mut self.0 {
            Kind::Incoming(_, left) | Kind::Other(_, left) => *left = most,
            Kind::Full(bytes) if bytes.len() > most => {
                return Self::stream(futures_util::stream::iter([Err::<Bytes, _>(too_large())]));
            }
            _ => {}
        }
        self
    }

    /// The next piece, or `None` at the end.
    pub async fn next(&mut self) -> Option<Result<Bytes>> {
        loop {
            match poll_fn(|cx| http_body::Body::poll_frame(Pin::new(&mut *self), cx)).await? {
                Ok(frame) => {
                    if let Ok(data) = frame.into_data() {
                        return Some(Ok(data));
                    }
                }
                Err(error) => return Some(Err(error)),
            }
        }
    }

    /// The pieces as a [`Stream`], for what wants one.
    pub fn pieces(self) -> impl Stream<Item = Result<Bytes, Stopped>> + Send + Unpin + 'static {
        futures_util::stream::unfold(self, async |mut body| {
            let piece = body.next().await?;
            Some((piece.map_err(Stopped), body))
        })
        .boxed()
    }

    /// Everything, if it is not more than this: `body.bytes("1mb").await?`.
    pub async fn bytes(mut self, most: impl IntoSize) -> Result<Bytes> {
        let most = most.into_size();
        if let Kind::Full(bytes) = self.0 {
            return if bytes.len() > most { Err(too_large()) } else { Ok(bytes) };
        }
        let Some(first) = self.next().await.transpose()? else {
            return Ok(Bytes::new());
        };
        if first.len() > most {
            return Err(too_large());
        }
        // Most bodies come in one piece, and are not copied.
        let Some(second) = self.next().await.transpose()? else {
            return Ok(first);
        };
        let mut all = BytesMut::with_capacity(first.len() + second.len());
        all.extend_from_slice(&first);
        let mut piece = second;
        loop {
            if all.len() + piece.len() > most {
                return Err(too_large());
            }
            all.extend_from_slice(&piece);
            match self.next().await.transpose()? {
                Some(next) => piece = next,
                None => return Ok(all.freeze()),
            }
        }
    }
}

/// Why a body ended early. It is a standard error, which [`Error`] is not.
#[derive(Debug)]
pub struct Stopped(pub Error);

impl fmt::Display for Stopped {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        self.0.fmt(f)
    }
}

impl std::error::Error for Stopped {}

pub(crate) fn too_large() -> Error {
    Error::too_large("This is larger than what is taken here.")
}

impl http_body::Body for Body {
    type Data = Bytes;
    type Error = Error;

    fn poll_frame(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
    ) -> Poll<Option<Result<Frame<Bytes>>>> {
        match &mut self.0 {
            Kind::Empty => Poll::Ready(None),
            Kind::Full(bytes) => {
                let bytes = std::mem::take(bytes);
                self.0 = Kind::Empty;
                Poll::Ready((!bytes.is_empty()).then(|| Ok(Frame::data(bytes))))
            }
            Kind::Incoming(body, left) => {
                // When it says how long it is, none of what is too much has to be read.
                if body.get_mut().size_hint().lower() > *left as u64 {
                    self.0 = Kind::Empty;
                    return Poll::Ready(Some(Err(too_large())));
                }
                let frame = ready!(Pin::new(body.get_mut()).poll_frame(cx));
                Poll::Ready(match frame {
                    Some(Ok(frame)) => {
                        let size = frame.data_ref().map_or(0, Bytes::len);
                        if size > *left {
                            self.0 = Kind::Empty;
                            Some(Err(too_large()))
                        } else {
                            *left -= size;
                            Some(Ok(frame))
                        }
                    }
                    Some(Err(error)) => {
                        Some(Err(Error::invalid("The request ended too early.").because(error)))
                    }
                    None => None,
                })
            }
            Kind::Stream(stream) => {
                stream.get_mut().poll_next_unpin(cx).map(|piece| piece.map(|p| p.map(Frame::data)))
            }
            Kind::Other(body, left) => {
                let frame = ready!(body.get_mut().as_mut().poll_frame(cx));
                let size = frame.as_ref().and_then(|frame| frame.as_ref().ok()?.data_ref());
                let size = size.map_or(0, Bytes::len);
                if size > *left {
                    self.0 = Kind::Empty;
                    return Poll::Ready(Some(Err(too_large())));
                }
                *left -= size;
                Poll::Ready(frame)
            }
        }
    }

    fn is_end_stream(&self) -> bool {
        match &self.0 {
            Kind::Empty => true,
            Kind::Full(bytes) => bytes.is_empty(),
            _ => false,
        }
    }

    fn size_hint(&self) -> SizeHint {
        match &self.0 {
            Kind::Empty => SizeHint::with_exact(0),
            Kind::Full(bytes) => SizeHint::with_exact(bytes.len() as u64),
            Kind::Incoming(body, _) => body.lock().size_hint(),
            Kind::Stream(_) => SizeHint::default(),
            Kind::Other(body, _) => body.lock().size_hint(),
        }
    }
}

macro_rules! from {
    ($($type:ty)*) => {$(
        impl From<$type> for Body {
            fn from(value: $type) -> Self {
                Self(Kind::Full(value.into()))
            }
        }
    )*};
}

from!(Bytes String &'static str Vec<u8> &'static [u8]);

impl From<()> for Body {
    fn from((): ()) -> Self {
        Self::empty()
    }
}

impl fmt::Debug for Body {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match &self.0 {
            Kind::Empty => f.write_str("Body(empty)"),
            Kind::Full(bytes) => write!(f, "Body({} bytes)", bytes.len()),
            _ => f.write_str("Body(stream)"),
        }
    }
}
