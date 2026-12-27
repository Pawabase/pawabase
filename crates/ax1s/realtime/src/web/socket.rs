//! An open WebSocket.

use super::frame::{self, BINARY, CLOSE, Came, Frame, PING, PONG, Reader, TEXT, Why};
use crate::{
    Live, Member, Message, Place, Presence, Subscription, message::Kind, subscription::Found,
};
use ax1s_core::{Error, Result};
use ax1s_http::{Io, Stopping};
use bytes::{Buf, BytesMut};
use futures_util::{Stream, StreamExt, future::BoxFuture, stream::BoxStream};
use serde::{Serialize, de::DeserializeOwned};
use std::{
    future::poll_fn,
    pin::Pin,
    task::{Context, Poll},
    time::Duration,
};
use tokio::{
    io::{AsyncWrite, AsyncWriteExt},
    sync::oneshot,
    time::{Instant, Interval, interval_at, timeout},
};
use tokio_util::io::poll_read_buf;

/// How often it asks whether the other side is still there.
const BEAT: Duration = Duration::from_secs(25);
/// How long the other side may take nothing of what is sent.
const STUCK: Duration = Duration::from_secs(15);
/// How long saying goodbye may take.
const GOODBYE: Duration = Duration::from_secs(5);
/// How much is written at once. More waits in its topic, where it costs nothing.
const BATCH: usize = 64 << 10;

/// An open WebSocket, the first argument of a [`#[ws]`](crate::ws) route.
///
/// [`next`](Self::next) and [`read`](Self::read) wait for what comes in. While they do, pings are
/// answered and what is published to subscribed topics goes out, so come back to them soon: do long
/// work in a task of its own.
///
/// It closes when the route returns. With an error, the other side is told why.
pub struct Socket {
    /// Only gone while it is dropped.
    inner: Option<Box<Inner>>,
    home: Option<oneshot::Sender<Box<Inner>>>,
}

pub(crate) struct Inner {
    io: Io,
    input: BytesMut,
    out: BytesMut,
    reader: Reader,
    largest: usize,
    beat: Interval,
    heard: Instant,
    /// How long the other side may say nothing, not even that it is there.
    silence: Duration,
    /// When something last went out, or was put in an empty line.
    wrote: Instant,
    unflushed: bool,
    source: Option<BoxStream<'static, Frame>>,
    stop: BoxFuture<'static, ()>,
    open: bool,
    topics: Option<Subscription>,
    stays: Vec<(String, Presence)>,
    /// What is published goes out with its topic and id, and not bare.
    pub wrapped: bool,
    pub me: Option<Member>,
}

impl Socket {
    pub(super) fn new(inner: Inner, home: oneshot::Sender<Box<Inner>>) -> Self {
        Self { inner: Some(Box::new(inner)), home: Some(home) }
    }

    pub(super) fn inner(&mut self) -> &mut Inner {
        // It is put there by `new` and only taken by `drop`.
        self.inner.as_mut().expect("the socket is open while it is not dropped")
    }

    /// What comes in next, or `None` when it is over: the other side closed or is gone, or the app
    /// stops.
    pub async fn next(&mut self) -> Option<Frame> {
        self.inner().next().await
    }

    /// The next frame as JSON.
    ///
    /// ```
    /// use ax1s_realtime::{Result, Socket, ws};
    ///
    /// #[derive(serde::Deserialize)]
    /// #[serde(tag = "type", rename_all = "lowercase")]
    /// enum Says { Move { x: i32, y: i32 }, Stop }
    ///
    /// #[ws("/robot")]
    /// async fn robot(mut socket: Socket) -> Result {
    ///     while let Some(says) = socket.read::<Says>().await? {
    ///         match says {
    ///             Says::Move { x, y } => socket.json(&(x, y)).await?,
    ///             Says::Stop => break,
    ///         }
    ///     }
    ///     Ok(())
    /// }
    /// ```
    pub async fn read<T: DeserializeOwned>(&mut self) -> Result<Option<T>> {
        self.next().await.map(|frame| frame.json()).transpose()
    }

    /// Sends text or bytes.
    pub async fn send(&mut self, frame: impl Into<Frame>) -> Result {
        let frame = frame.into();
        self.inner().send(if frame.text { TEXT } else { BINARY }, &frame.data).await
    }

    /// Sends something as JSON.
    pub async fn json(&mut self, value: &(impl Serialize + ?Sized)) -> Result {
        let text = serde_json::to_vec(value)?;
        self.inner().send(TEXT, &text).await
    }

    /// From now on, what is published to this topic goes to this socket, as it was published. It
    /// costs next to nothing, however many listen.
    ///
    /// Someone who is too slow for their topic is let go, and can connect again.
    pub async fn subscribe(&mut self, live: &Live, topic: &str) -> Result<Place> {
        self.inner().topics(live)?.join(topic).await
    }

    /// Subscribes from after a message on. `false` says that some are not kept any more, so that
    /// the other side has to load what it shows anew.
    pub async fn resume(&mut self, live: &Live, topic: &str, last: Place) -> Result<bool> {
        let topics = self.inner().topics(live)?;
        topics.join_after(topic, last).await?;
        Ok(!topics.take_lost(topic))
    }

    /// Ends a subscription, and with it what [`enter`](Self::enter) and [`watch`](Self::watch) did.
    pub fn unsubscribe(&mut self, topic: &str) {
        let inner = self.inner();
        if let Some(topics) = &mut inner.topics {
            topics.leave(topic);
        }
        inner.stays.retain(|(known, _)| known != topic);
    }

    /// Lets others see that someone is in a topic, for as long as this socket is open.
    pub async fn enter(
        &mut self,
        live: &Live,
        topic: &str,
        id: &str,
        info: &impl Serialize,
    ) -> Result {
        let stay = live.enter(topic, id, info).await?;
        self.inner().stay(topic, stay);
        Ok(())
    }

    /// Also sends who comes to a topic and goes: `{ "topic": …, "joined": { "id": …, "info": … } }`
    /// and `{ "topic": …, "left": { "id": … } }`. [`Live::members`] says who is there already.
    pub async fn watch(&mut self, live: &Live, topic: &str) -> Result {
        self.inner().topics(live)?.watch_members(topic).await
    }

    /// Sends all that this stream has, as fast as the other side takes it, while
    /// [`next`](Self::next) waits. Nothing is read from it that there is no room for. There is
    /// one at a time: another takes its place.
    ///
    /// ```
    /// use ax1s_realtime::{Result, Socket, ws};
    /// use futures_util::{StreamExt, stream};
    ///
    /// #[ws("/count")]
    /// async fn count(mut socket: Socket) -> Result {
    ///     socket.send_all(stream::iter(0..1_000_000).map(|n| n.to_string()));
    ///     while let Some(frame) = socket.next().await {
    ///         println!("{frame:?}");
    ///     }
    ///     Ok(())
    /// }
    /// ```
    pub fn send_all<S>(&mut self, frames: S)
    where
        S: Stream<Item: Into<Frame>> + Send + 'static,
    {
        self.inner().source = Some(frames.map(Into::into).boxed());
    }

    /// Closes it, with a code from 3000 to 4999 of your own, or 1000 when all is well.
    pub async fn close(mut self, code: u16, reason: &str) {
        self.inner().close(code, reason).await;
    }
}

impl Drop for Socket {
    fn drop(&mut self) {
        if let (Some(inner), Some(home)) = (self.inner.take(), self.home.take()) {
            drop(home.send(inner));
        }
    }
}

impl Inner {
    pub fn new(io: Io, stopping: Stopping, largest: usize, silence: Duration) -> Self {
        let beat = BEAT.min(silence / 2).max(Duration::from_millis(10));
        Self {
            io,
            input: BytesMut::new(),
            out: BytesMut::new(),
            reader: Reader::default(),
            largest,
            beat: interval_at(Instant::now() + beat, beat),
            heard: Instant::now(),
            silence,
            wrote: Instant::now(),
            unflushed: false,
            source: None,
            stop: Box::pin(async move { stopping.wait().await }),
            open: true,
            topics: None,
            stays: Vec::new(),
            wrapped: false,
            me: None,
        }
    }

    pub fn topics(&mut self, live: &Live) -> Result<&mut Subscription> {
        let topics = self.topics.get_or_insert_with(|| Subscription::new(live.clone()));
        match topics.is_of(live) {
            true => Ok(topics),
            false => Err(Error::internal("One socket can only use one `Live`.")),
        }
    }

    pub fn stay(&mut self, topic: &str, stay: Presence) {
        self.stays.push((topic.into(), stay));
    }

    pub fn stays(&self, topic: &str) -> bool {
        self.stays.iter().any(|(known, _)| known == topic)
    }

    pub async fn send(&mut self, kind: u8, data: &[u8]) -> Result {
        if self.open {
            frame::write(&mut self.out, kind, data);
            self.flush().await;
        }
        match self.open {
            true => Ok(()),
            false => Err(Error::unavailable("The other side is gone.")),
        }
    }

    /// Writes what is ready. Giving up halfway loses nothing: the rest stays in `out`.
    async fn flush(&mut self) {
        while self.open && !self.out.is_empty() {
            let wrote = timeout(STUCK, self.io.write_buf(&mut self.out)).await;
            self.open = matches!(wrote, Ok(Ok(size)) if size > 0);
        }
        self.open = self.open && matches!(timeout(STUCK, self.io.flush()).await, Ok(Ok(())));
        if self.out.is_empty() && self.out.capacity() > 4096 {
            // Most sockets are quiet most of the time, and there may be a great many.
            self.out = BytesMut::new();
        }
    }

    async fn close(&mut self, code: u16, reason: &str) {
        if !self.open {
            return;
        }
        // A control frame has room for 125 bytes, and a letter is not cut in two.
        let end = (0..=reason.len().min(123)).rev().find(|end| reason.is_char_boundary(*end));
        let reason = &reason[..end.unwrap_or(0)];
        let mut data = code.to_be_bytes().to_vec();
        data.extend_from_slice(reason.as_bytes());
        frame::write(&mut self.out, CLOSE, &data);
        self.open = false;
        let goodbye = async {
            self.io.write_all_buf(&mut self.out).await?;
            self.io.flush().await?;
            self.io.shutdown().await
        };
        let _ = timeout(GOODBYE, goodbye).await;
    }

    pub async fn finish(&mut self, result: Result) {
        match result {
            Ok(()) => self.close(1000, "").await,
            Err(error) if error.status() < 500 => self.close(1008, &error.to_string()).await,
            Err(_) => self.close(1011, "Something went wrong.").await,
        }
    }

    async fn next(&mut self) -> Option<Frame> {
        while self.open {
            let missing = match self.reader.read(&mut self.input, self.largest) {
                Ok(Came::Wait(missing)) => missing,
                Ok(Came::Frame(frame)) => return Some(frame),
                Ok(Came::Pong) => continue,
                Ok(Came::Ping(data)) => {
                    let _ = self.send(PONG, &data).await;
                    continue;
                }
                Ok(Came::Close(code)) => {
                    self.close(if code == 1005 { 1000 } else { code }, "").await;
                    break;
                }
                Err(Why(code, reason)) => {
                    self.close(code, reason).await;
                    break;
                }
            };
            self.input.reserve(missing.clamp(1024, BATCH));
            match poll_fn(|cx| self.poll_turn(cx)).await {
                Turn::Read => self.heard = Instant::now(),
                Turn::Gone => self.open = false,
                Turn::Lost => self.close(1013, "This was too slow. Connect again.").await,
                Turn::Stop => self.close(1001, "The server stops.").await,
                Turn::Beat if self.heard.elapsed() > self.silence => {
                    self.close(1001, "Nothing was heard from you.").await;
                }
                Turn::Beat if !self.out.is_empty() && self.wrote.elapsed() > STUCK => {
                    self.open = false;
                }
                Turn::Beat => frame::write(&mut self.out, PING, b""),
            }
        }
        None
    }
}

/// What came first while it waited.
enum Turn {
    Read,
    Gone,
    Lost,
    Stop,
    Beat,
}

impl Inner {
    /// Writes and reads at once, so that someone who takes nothing can still be heard.
    fn poll_turn(&mut self, cx: &mut Context<'_>) -> Poll<Turn> {
        if self.stop.as_mut().poll(cx).is_ready() {
            return Poll::Ready(Turn::Stop);
        }
        loop {
            // What is published joins the line, as far as there is room.
            let (room, mut lost) = (self.out.len() < BATCH, false);
            if let Some(topics) = self.topics.as_mut().filter(|_| room) {
                let (out, wrapped) = (&mut self.out, self.wrapped);
                let _ = topics.poll_read(cx, |found| {
                    lost |= put(out, found, wrapped);
                    out.len() < BATCH
                });
            }
            if lost {
                return Poll::Ready(Turn::Lost);
            }
            while let Some(source) = self.source.as_mut().filter(|_| self.out.len() < BATCH) {
                match source.poll_next_unpin(cx) {
                    Poll::Ready(Some(Frame { text, data })) => {
                        frame::write(&mut self.out, if text { TEXT } else { BINARY }, &data);
                    }
                    Poll::Ready(None) => self.source = None,
                    Poll::Pending => break,
                }
            }
            if self.out.is_empty() {
                break;
            }
            match Pin::new(&mut self.io).poll_write(cx, &self.out) {
                Poll::Ready(Ok(size @ 1..)) => {
                    self.out.advance(size);
                    (self.wrote, self.unflushed) = (Instant::now(), true);
                }
                Poll::Ready(_) => return Poll::Ready(Turn::Gone),
                Poll::Pending => break,
            }
        }
        if self.out.is_empty() {
            self.wrote = Instant::now();
            if self.out.capacity() > 4096 {
                // Most sockets are quiet most of the time, and there may be a great many.
                self.out = BytesMut::new();
            }
        }
        if self.unflushed {
            match Pin::new(&mut self.io).poll_flush(cx) {
                Poll::Ready(Ok(())) => self.unflushed = false,
                Poll::Ready(Err(_)) => return Poll::Ready(Turn::Gone),
                Poll::Pending => {}
            }
        }
        match poll_read_buf(Pin::new(&mut self.io), cx, &mut self.input) {
            Poll::Ready(Ok(1..)) => return Poll::Ready(Turn::Read),
            Poll::Ready(_) => return Poll::Ready(Turn::Gone),
            Poll::Pending => {}
        }
        self.beat.poll_tick(cx).map(|_| Turn::Beat)
    }
}

/// Writes what a topic has. `true` if something was lost that the other side cannot be told.
fn put(out: &mut BytesMut, found: Found<'_>, wrapped: bool) -> bool {
    let bare = |message: &Message| !wrapped && message.kind() == Kind::Message;
    match found {
        Found::Message(message) if bare(message) => frame::write(out, TEXT, message.data()),
        Found::Message(message) => frame::write(out, TEXT, message.wire()),
        Found::Missed(topic) if wrapped => {
            let text = serde_json::json!({ "topic": &**topic, "missed": true }).to_string();
            frame::write(out, TEXT, text.as_bytes());
        }
        Found::Missed(_) => return true,
    }
    false
}
