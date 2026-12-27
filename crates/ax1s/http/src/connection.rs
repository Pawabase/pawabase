//! The connection a request came over: who is there, when to stop, and taking it over.

use crate::{Error, FromParts, OrError, Result, context};
use http::{header, request::Parts};
use hyper::upgrade::{OnUpgrade, Upgraded};
use hyper_util::rt::TokioIo;
use std::{
    io,
    net::SocketAddr,
    pin::Pin,
    sync::Arc,
    task::{Context, Poll},
};
use tokio::{
    io::{AsyncRead, AsyncWrite, ReadBuf},
    sync::{OwnedSemaphorePermit, watch},
};

/// One for each connection, shared by its requests.
#[derive(Default)]
pub(crate) struct Connection {
    pub peer: Option<SocketAddr>,
    pub stopping: Stopping,
    /// The place it takes among the app's `max_connections`.
    pub _place: Option<OwnedSemaphorePermit>,
}

/// Says when the app stops, to whatever stays open longer than one answer. The app waits for it to
/// be dropped, but no longer than `drain`.
///
/// ```
/// use ax1s_http::{Stopping, get};
///
/// #[get("/work")]
/// async fn work(stopping: Stopping) -> &'static str {
///     tokio::select! {
///         () = stopping.wait() => "The app stops.",
///         () = std::future::ready(()) => "Done.",
///     }
/// }
/// ```
#[derive(Debug, Clone, Default)]
pub struct Stopping(pub(crate) Option<watch::Receiver<()>>);

impl Stopping {
    /// Waits until the app is asked to stop.
    pub async fn wait(&self) {
        match self.0.clone() {
            // Gone altogether counts too.
            Some(mut told) => drop(told.changed().await),
            // In a test without a port.
            None => std::future::pending().await,
        }
    }
}

impl FromParts for Stopping {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let connection = context::of(parts).map(|context| context.connection.stopping.clone());
        Ok(connection.unwrap_or_default())
    }
}

/// Takes over the connection, to speak something else on it, such as WebSocket. It is
/// there when the request asks for it: take `Option<Upgrade>` when it may also not.
///
/// Answer with `101 Switching Protocols`, and wait for [`Upgrade::io`] in a task of its own.
pub struct Upgrade {
    ready: OnUpgrade,
    to: String,
    connection: Arc<Connection>,
}

impl Upgrade {
    /// What the request wants to speak, in small letters: `websocket`.
    pub fn to(&self) -> &str {
        &self.to
    }

    /// The connection, once the answer was sent.
    pub async fn io(self) -> Result<Io> {
        let io = self.ready.await.map_err(|error| {
            Error::unavailable("The connection could not be taken over.").because(error)
        })?;
        Ok(Io { io: TokioIo::new(io), _connection: self.connection })
    }
}

impl FromParts for Upgrade {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let to = parts.headers.get(header::UPGRADE).and_then(|value| value.to_str().ok());
        let to = to.map(str::to_ascii_lowercase);
        let ready = parts.extensions.remove::<OnUpgrade>();
        let connection = context::of(parts).map(|context| context.connection.clone());
        let all = to.zip(ready).zip(connection);
        let ((to, ready), connection) = all.or_invalid("This request does not ask to upgrade.")?;
        Ok(Self { ready, to, connection })
    }
}

/// A connection that was taken over. It still counts as one of the app's `max_connections`.
pub struct Io {
    io: TokioIo<Upgraded>,
    _connection: Arc<Connection>,
}

impl AsyncRead for Io {
    fn poll_read(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buffer: &mut ReadBuf<'_>,
    ) -> Poll<io::Result<()>> {
        Pin::new(&mut self.io).poll_read(cx, buffer)
    }
}

impl AsyncWrite for Io {
    fn poll_write(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        bytes: &[u8],
    ) -> Poll<io::Result<usize>> {
        Pin::new(&mut self.io).poll_write(cx, bytes)
    }

    fn poll_flush(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        Pin::new(&mut self.io).poll_flush(cx)
    }

    fn poll_shutdown(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        Pin::new(&mut self.io).poll_shutdown(cx)
    }
}
