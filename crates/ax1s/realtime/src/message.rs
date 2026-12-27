//! One message, written once and shared by everyone who gets it.

use ax1s_core::{Error, Result};
use bytes::Bytes;
use serde::{Serialize, de::DeserializeOwned};
use std::{fmt, io::Write, ops::Range, str::FromStr, sync::Arc, time::Instant};

/// Where a message stands in its topic. The first half changes when a topic starts anew, so an
/// old place is never taken for a new one.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct Place {
    pub(crate) era: u64,
    pub(crate) number: u64,
}

impl fmt::Display for Place {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{:x}-{}", self.era, self.number)
    }
}

impl FromStr for Place {
    type Err = Error;

    fn from_str(text: &str) -> Result<Self> {
        let read = || {
            let (era, number) = text.split_once('-')?;
            Some(Self { era: u64::from_str_radix(era, 16).ok()?, number: number.parse().ok()? })
        };
        read().ok_or_else(|| Error::invalid("This is not the id of a message."))
    }
}

/// What a message says.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Kind {
    /// Something that was published.
    #[default]
    Message,
    /// Someone came.
    Joined,
    /// Someone went.
    Left,
}

impl Kind {
    /// The key in JSON behind which the content stands.
    pub(crate) fn key(self) -> &'static str {
        match self {
            Self::Message => "data",
            Self::Joined => "joined",
            Self::Left => "left",
        }
    }

    #[cfg(feature = "redis")]
    pub(crate) fn of(key: &str) -> Option<Self> {
        [Self::Message, Self::Joined, Self::Left].into_iter().find(|kind| kind.key() == key)
    }
}

/// Something that was published to a topic. Cheap to clone.
#[derive(Clone)]
pub struct Message(Arc<Inner>);

struct Inner {
    channel: Arc<str>,
    place: Place,
    kind: Kind,
    name: Option<Box<str>>,
    from: Option<Box<str>>,
    /// All of it as JSON, as it goes to a browser.
    wire: Bytes,
    data: Range<usize>,
    born: Instant,
}

impl Message {
    /// The topic it was published to.
    pub fn topic(&self) -> &str {
        &self.0.channel
    }

    /// Where it stands in its topic. Listen from there with
    /// [`Live::subscribe_after`](crate::Live::subscribe_after).
    pub fn place(&self) -> Place {
        self.0.place
    }

    /// A message, or someone who came or went.
    pub fn kind(&self) -> Kind {
        self.0.kind
    }

    /// The name it was given, such as `moved`.
    pub fn name(&self) -> Option<&str> {
        self.0.name.as_deref()
    }

    /// Who sent it, when it came from a member and not from the server.
    pub fn from(&self) -> Option<&str> {
        self.0.from.as_deref()
    }

    /// The content.
    pub fn json<T: DeserializeOwned>(&self) -> Result<T> {
        Ok(serde_json::from_slice(&self.0.wire[self.0.data.clone()])?)
    }

    /// The content as it was written, in JSON.
    pub fn text(&self) -> &str {
        std::str::from_utf8(&self.0.wire[self.0.data.clone()]).unwrap_or_default()
    }

    #[cfg(feature = "http")]
    pub(crate) fn data(&self) -> &[u8] {
        &self.0.wire[self.0.data.clone()]
    }

    /// `{ "topic": …, "data": …, "id": … }`, as a browser gets it.
    pub fn wire(&self) -> &Bytes {
        &self.0.wire
    }

    pub(crate) fn born(&self) -> Instant {
        self.0.born
    }
}

impl fmt::Debug for Message {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&String::from_utf8_lossy(&self.0.wire))
    }
}

/// A message that has no place yet. Everything slow is done before the topic is locked.
pub(crate) struct Draft {
    kind: Kind,
    name: Option<Box<str>>,
    from: Option<Box<str>>,
    wire: Vec<u8>,
    data: Range<usize>,
}

/// The longest place there is, with its key and quotes.
const TAIL: usize = 48;

impl Draft {
    pub fn new(channel: &str, kind: Kind, data: &(impl Serialize + ?Sized)) -> Result<Self> {
        let mut wire = Vec::with_capacity(channel.len() + 128 + TAIL);
        wire.extend_from_slice(b"{\"topic\":");
        serde_json::to_writer(&mut wire, channel)?;
        wire.extend_from_slice(b",\"");
        wire.extend_from_slice(kind.key().as_bytes());
        wire.extend_from_slice(b"\":");
        let start = wire.len();
        serde_json::to_writer(&mut wire, data)?;
        let data = start..wire.len();
        Ok(Self { kind, name: None, from: None, wire, data })
    }

    pub fn name(&mut self, name: &str) {
        self.name = Some(name.into());
        self.add("name", name);
    }

    pub fn from(&mut self, from: &str) {
        self.from = Some(from.into());
        self.add("from", from);
    }

    fn add(&mut self, key: &str, value: &str) {
        // Text always becomes JSON, and writing to a `Vec` cannot fail.
        let _ = write!(self.wire, ",\"{key}\":");
        let _ = serde_json::to_writer(&mut self.wire, value);
    }

    pub fn len(&self) -> usize {
        self.data.len()
    }

    /// `kind`, `name`, `from` and the content, each on a line, for another server.
    #[cfg(feature = "redis")]
    pub fn body(&self) -> Vec<u8> {
        let mut body = Vec::with_capacity(self.data.len() + 64);
        let names = [Some(self.kind.key()), self.name.as_deref(), self.from.as_deref()];
        for name in names {
            body.extend_from_slice(name.unwrap_or_default().as_bytes());
            body.push(b'\n');
        }
        body.extend_from_slice(&self.wire[self.data.clone()]);
        body
    }

    #[cfg(feature = "redis")]
    pub fn read(channel: &str, body: &str) -> Option<Self> {
        let mut lines = body.splitn(4, '\n');
        let kind = Kind::of(lines.next()?)?;
        let (name, from, data) = (lines.next()?, lines.next()?, lines.next()?);
        let data: &serde_json::value::RawValue = serde_json::from_str(data).ok()?;
        let mut draft = Self::new(channel, kind, data).ok()?;
        if !name.is_empty() {
            draft.name(name);
        }
        if !from.is_empty() {
            draft.from(from);
        }
        Some(draft)
    }

    pub fn place(self, channel: Arc<str>, place: Place) -> Message {
        self.born(channel, place, Instant::now())
    }

    pub fn born(mut self, channel: Arc<str>, place: Place, born: Instant) -> Message {
        self.wire.reserve(TAIL);
        let _ = write!(self.wire, ",\"id\":\"{place}\"}}");
        Message(Arc::new(Inner {
            channel,
            place,
            kind: self.kind,
            name: self.name,
            from: self.from,
            wire: self.wire.into(),
            data: self.data,
            born,
        }))
    }
}
