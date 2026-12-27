//! Events that are sent while the page is open.

use super::IntoResponse;
use crate::{Body, Response, router::Endless};
use ax1s_core::{Error, IntoDuration};
use bytes::Bytes;
use futures_core::Stream;
use futures_util::{StreamExt, stream::BoxStream};
use serde::Serialize;
use std::{
    fmt::Write,
    pin::Pin,
    task::{Context, Poll},
    time::Duration,
};
use tokio::time::{Instant, Sleep, sleep};

/// Live updates, which a page reads with `new EventSource("/prices")`. They end when the app stops,
/// and the browser connects again by itself.
///
/// ```
/// use ax1s_http::{Event, Sse};
/// use futures_util::{StreamExt, stream};
///
/// async fn count() -> Sse {
///     Sse::new(stream::iter(1..=3).map(|n| Event::json(&n))).keep_alive("15s")
/// }
/// ```
pub struct Sse {
    events: BoxStream<'static, Result<Event, Error>>,
    keep_alive: Option<Duration>,
}

impl Sse {
    /// Sends each [`Event`] of the stream. An error ends it, and goes to the log.
    pub fn new<S>(events: S) -> Self
    where
        S: Stream<Item: IntoEvent> + Send + 'static,
    {
        Self { events: events.map(IntoEvent::into_event).boxed(), keep_alive: None }
    }

    /// Sends a sign of life when nothing happened for this long, so that proxies keep the
    /// connection open.
    pub fn keep_alive(mut self, every: impl IntoDuration) -> Self {
        self.keep_alive = Some(every.into_duration());
        self
    }
}

impl IntoResponse for Sse {
    fn into_response(self) -> Response {
        let body = match self.keep_alive {
            None => Body::stream(self.events.map(|event| event.map(|event| Bytes::from(event.0)))),
            Some(every) => {
                let sleep = Box::pin(sleep(every));
                Body::stream(Alive { events: self.events, every, sleep })
            }
        };
        let headers = [
            ("content-type", "text/event-stream"),
            ("cache-control", "no-cache"),
            ("x-accel-buffering", "no"),
        ];
        let mut answer = (headers, body).into_response();
        answer.extensions_mut().insert(Endless);
        answer
    }
}

struct Alive {
    events: BoxStream<'static, Result<Event, Error>>,
    every: Duration,
    sleep: Pin<Box<Sleep>>,
}

impl Stream for Alive {
    type Item = Result<Bytes, Error>;

    fn poll_next(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Option<Self::Item>> {
        let this = &mut *self;
        let next = match this.events.poll_next_unpin(cx) {
            Poll::Ready(event) => event.map(|event| event.map(|event| Bytes::from(event.0))),
            Poll::Pending => {
                std::task::ready!(this.sleep.as_mut().poll(cx));
                Some(Ok(Bytes::from_static(b":\n\n")))
            }
        };
        this.sleep.as_mut().reset(Instant::now() + this.every);
        Poll::Ready(next)
    }
}

/// One event.
#[derive(Debug, Clone)]
pub struct Event(String);

impl Event {
    /// An event with text.
    pub fn text(text: impl AsRef<str>) -> Self {
        let mut event = String::new();
        // A lone `\r` ends a line too, for a browser.
        for line in text.as_ref().replace("\r\n", "\n").split(['\n', '\r']) {
            let _ = writeln!(event, "data: {line}");
        }
        event.push('\n');
        Self(event)
    }

    /// An event with JSON.
    pub fn json(value: &impl Serialize) -> Self {
        match serde_json::to_string(value) {
            Ok(json) => Self(format!("data: {json}\n\n")),
            Err(error) => {
                tracing::error!("an event cannot be written as JSON: {error}");
                Self(":\n\n".into())
            }
        }
    }

    /// The name a page listens for with `addEventListener`.
    pub fn name(self, name: &str) -> Self {
        self.field("event", name)
    }

    /// An id. After a break the browser sends the last one back as `last-event-id`.
    pub fn id(self, id: impl ToString) -> Self {
        self.field("id", &id.to_string())
    }

    /// How long a browser waits before it connects again.
    pub fn retry(self, wait: impl IntoDuration) -> Self {
        self.field("retry", &wait.into_duration().as_millis().to_string())
    }

    fn field(mut self, name: &str, value: &str) -> Self {
        let value = value.replace(['\n', '\r', '\0'], " ");
        self.0.insert_str(0, &format!("{name}: {value}\n"));
        self
    }
}

/// An [`Event`], or a `Result` of one.
pub trait IntoEvent {
    /// Makes the event.
    fn into_event(self) -> Result<Event, Error>;
}

impl IntoEvent for Event {
    fn into_event(self) -> Result<Event, Error> {
        Ok(self)
    }
}

impl<E: Into<Error>> IntoEvent for Result<Event, E> {
    fn into_event(self) -> Result<Event, Error> {
        self.map_err(Into::into)
    }
}
