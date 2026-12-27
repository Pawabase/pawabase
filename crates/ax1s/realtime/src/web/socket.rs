//! An open WebSocket.

use super::frame::{self, BINARY, CLOSE, Came, Frame, PING, PONG, Reader, TEXT, Why};
use crate::{
    Live, Member, Message, Place, Presence, Subscription, message::Kind, subscription::Found,
};
use ax1s_core::{Error, Result};
use ax1s_http::{Io, Stopping};
use bytes::BytesMut;
use futures_util::future::BoxFuture;
use serde::{Serialize, de::DeserializeOwned};
use std::{future::poll_fn, time::Duration};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    sync::oneshot,
    time::{Instant, Interval, interval_at, timeout},
};

/// How often it asks whether the other side is still there, and how long that may say nothing.
const BEAT: Duration = Duration::from_secs(25);
const SILENCE: Duration = Duration::from_secs(60);
/// How long the other side may take nothing of what is sent.
const STUCK: Duration = Duration::from_secs(15);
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
    pub fn new(io: Io, stopping: Stopping, largest: usize) -> Self {
        Self {
            io,
            input: BytesMut::new(),
            out: BytesMut::new(),
            reader: Reader::default(),
            largest,
            beat: interval_at(Instant::now() + BEAT, BEAT),
            heard: Instant::now(),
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
        self.flush().await;
        self.open = false;
        let _ = timeout(Duration::from_secs(1), self.io.shutdown()).await;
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
            self.flush().await;
            if !self.open {
                break;
            }
            self.input.reserve(missing.clamp(1024, BATCH));
            let (out, wrapped, mut lost) = (&mut self.out, self.wrapped, false);
            let topics = &mut self.topics;
            let news = poll_fn(|cx| match topics {
                None => std::task::Poll::Pending,
                Some(topics) => topics.poll_read(cx, |found| {
                    lost |= put(out, found, wrapped);
                    out.len() < BATCH
                }),
            });
            tokio::select! {
                () = &mut self.stop => {
                    self.close(1001, "The server stops.").await;
                    break;
                }
                read = self.io.read_buf(&mut self.input) => match read {
                    Ok(1..) => self.heard = Instant::now(),
                    _ => self.open = false,
                },
                () = news => if lost {
                    self.close(1013, "This was too slow. Connect again.").await;
                },
                _ = self.beat.tick() => {
                    if self.heard.elapsed() > SILENCE {
                        self.open = false;
                    } else {
                        frame::write(&mut self.out, PING, b"");
                    }
                }
            }
        }
        None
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
