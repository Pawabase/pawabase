//! From a request to an open socket.

use super::socket::{Inner, Socket};
use ax1s_core::{Error, IntoDuration, IntoSize, Result};
use ax1s_http::{__private::Asked, FromParts, OrError, Parts, Response, Status, Stopping, Upgrade};
use base64::{Engine, prelude::BASE64_STANDARD};
use sha1::{Digest, Sha1};
use std::time::Duration;
use tokio::sync::oneshot;

/// A request that wants a WebSocket.
pub struct Opening {
    upgrade: Upgrade,
    stopping: Stopping,
    accept: String,
    /// The page that asks, and the address it asked.
    origin: Option<String>,
    host: String,
    origins: Vec<String>,
    largest: usize,
    silence: Duration,
}

impl FromParts for Opening {
    async fn from_parts(parts: &mut Parts) -> Result<Self> {
        let header = |name: &str| parts.headers.get(name).and_then(|value| value.to_str().ok());
        let text = "This is for WebSockets: open it with `new WebSocket(…)`.";
        let wrong = || Error::invalid(text).code("not_a_websocket");
        if header("sec-websocket-version") != Some("13") {
            return Err(wrong());
        }
        let key = header("sec-websocket-key").ok_or_else(wrong)?;
        let accept = accept(key);
        let origin = header("origin").map(str::to_ascii_lowercase);
        let host = header("host").map(str::to_ascii_lowercase).unwrap_or_default();
        let stopping = Stopping::from_parts(parts).await?;
        let upgrade = Upgrade::from_parts(parts).await.ok().filter(|it| it.to() == "websocket");
        let upgrade = upgrade.ok_or_else(wrong)?;
        let (origins, largest, silence) = (Vec::new(), 256 << 10, Duration::from_secs(60));
        Ok(Self { upgrade, stopping, accept, origin, host, origins, largest, silence })
    }
}

/// Proves that the key was read.
fn accept(key: &str) -> String {
    let hash = Sha1::new().chain_update(key).chain_update("258EAFA5-E914-47DA-95CA-C5AB0DC85B11");
    BASE64_STANDARD.encode(hash.finalize())
}

impl Opening {
    /// Reads what the request says about it.
    pub async fn ask(asked: &mut Asked) -> Result<Self> {
        asked.part().await
    }

    /// Pages of these sites may open it too.
    pub fn from<T: AsRef<str>>(mut self, origins: &[T]) -> Self {
        self.origins = origins.iter().map(|origin| origin.as_ref().to_ascii_lowercase()).collect();
        self
    }

    /// The largest frame it takes.
    pub fn max_message(mut self, size: impl IntoSize) -> Self {
        self.largest = size.into_size();
        self
    }

    /// How long the other side may say nothing before it is let go, 60 seconds if this is not
    /// set. It is asked a few times before that, and a browser answers by itself.
    pub fn silence(mut self, most: impl IntoDuration) -> Self {
        self.silence = most.into_duration();
        self
    }

    /// A browser lets any page open a WebSocket to any site, and sends its cookies along. So a page
    /// of another site is only let in when the route says so. What is no browser says no origin.
    pub fn check(self) -> Result<Self> {
        let fine = self.origin.as_deref().is_none_or(|origin| {
            let own = origin.split_once("://").is_some_and(|(_, host)| host == self.host);
            own || self.origins.iter().any(|known| known == "*" || known == origin)
        });
        fine.then_some(self).or_forbidden("Pages of this site may not connect here.")
    }

    /// Answers, and runs the route once the socket is open.
    pub fn start<Run, Later>(self, run: Run) -> Response
    where
        Run: FnOnce(Socket) -> Later + Send + 'static,
        Later: Future<Output = Result> + Send + 'static,
    {
        let Self { upgrade, stopping, accept, largest, silence, .. } = self;
        tokio::spawn(async move {
            let io = match upgrade.io().await {
                Ok(io) => io,
                Err(error) => return tracing::debug!("a socket did not open: {error:?}"),
            };
            let (home, back) = oneshot::channel();
            let result = run(Socket::new(Inner::new(io, stopping, largest, silence), home)).await;
            if let Err(error) = &result
                && error.status() >= 500
            {
                tracing::error!("{error:?}");
            }
            // The route dropped it, or something it was given to still will.
            if let Ok(mut inner) = back.await {
                inner.finish(result).await;
            }
        });
        let mut answer = Response::default();
        *answer.status_mut() = Status::SWITCHING_PROTOCOLS;
        let headers = answer.headers_mut();
        for (name, value) in [("connection", "Upgrade"), ("upgrade", "websocket")] {
            headers.insert(name, ax1s_http::HeaderValue::from_static(value));
        }
        // Base64 is always a header.
        if let Ok(accept) = accept.parse() {
            headers.insert("sec-websocket-accept", accept);
        }
        answer
    }
}

/// What a `#[ws]` route can return.
#[diagnostic::on_unimplemented(
    message = "a WebSocket route cannot return `{Self}`",
    note = "return nothing, or a `Result`"
)]
pub trait Ending {
    /// What went wrong, if something did.
    fn end(self) -> Result;
}

impl Ending for () {
    fn end(self) -> Result {
        Ok(())
    }
}

impl<E: Into<Error>> Ending for Result<(), E> {
    fn end(self) -> Result {
        self.map_err(Into::into)
    }
}

#[cfg(test)]
#[test]
fn the_key_of_the_standard() {
    assert_eq!(accept("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=");
}
