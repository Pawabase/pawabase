//! One topic: a short log of what was published, and who listens.
//!
//! Nobody gets a copy of a message in a queue of their own. A listener only knows how far in the
//! log it is, so publishing costs one flag for each listener, whatever the size of the message, and
//! someone who is slow or was away reads on from where they were.

use crate::message::{Draft, Message, Place};
use futures_util::task::AtomicWaker;
use hashbrown::HashMap;
use parking_lot::{Mutex, RwLock};
use std::{
    collections::VecDeque,
    sync::{
        Arc,
        atomic::{AtomicBool, AtomicU64, Ordering},
    },
    time::{Duration, Instant},
};

/// How much a topic keeps.
#[derive(Debug, Clone, Copy)]
pub(crate) struct Keep {
    pub messages: usize,
    pub bytes: usize,
    pub time: Duration,
}

pub(crate) struct Topic {
    /// As the hub knows it: with a mark in front when it is about members.
    pub key: Arc<str>,
    /// As people know it.
    pub channel: Arc<str>,
    pub log: RwLock<Log>,
    seats: RwLock<HashMap<u64, Arc<Seat>>>,
    next_seat: AtomicU64,
    /// Told when the log is complete. Only a topic in Redis has to wait for that.
    pub ready: tokio::sync::Notify,
}

pub(crate) struct Log {
    pub era: u64,
    /// The number the next message gets.
    pub next: u64,
    messages: VecDeque<Message>,
    bytes: usize,
    pub last: Instant,
    /// `false` while what is missing is being fetched.
    pub whole: bool,
    /// What comes in meanwhile.
    #[cfg(feature = "redis")]
    pub early: Vec<Message>,
}

/// One listener in one topic.
pub(crate) struct Seat {
    /// Set when there is something new, so that ten messages wake a listener once.
    pub news: AtomicBool,
    pub index: usize,
    pub mailbox: Arc<Mailbox>,
}

/// What wakes one listener, for all of its topics.
#[derive(Default)]
pub(crate) struct Mailbox {
    pub news: Mutex<Vec<usize>>,
    pub waker: AtomicWaker,
}

impl Seat {
    /// Says that there is something new.
    pub fn ring(&self) {
        if !self.news.swap(true, Ordering::AcqRel) {
            self.mailbox.news.lock().push(self.index);
            self.mailbox.waker.wake();
        }
    }
}

impl Log {
    pub fn new(era: u64, whole: bool) -> Self {
        Self {
            era,
            next: 1,
            messages: VecDeque::new(),
            bytes: 0,
            last: Instant::now(),
            whole,
            #[cfg(feature = "redis")]
            early: Vec::new(),
        }
    }

    /// The number of the oldest message that is still here.
    pub fn first(&self) -> u64 {
        self.next - self.messages.len() as u64
    }

    pub fn is_empty(&self) -> bool {
        self.messages.is_empty()
    }

    /// Starts anew, with nothing before this place.
    #[cfg(feature = "redis")]
    pub fn restart(&mut self, place: Place) {
        (self.era, self.next, self.bytes) = (place.era, place.number, 0);
        self.messages.clear();
    }

    pub fn push(&mut self, message: Message, keep: &Keep) {
        self.next = message.place().number + 1;
        self.last = message.born();
        self.bytes += message.wire().len();
        self.messages.push_back(message);
        // The newest always stays, or nobody would get it.
        while self.messages.len() > 1
            && (self.messages.len() > keep.messages || self.bytes > keep.bytes)
        {
            self.drop_first();
        }
    }

    pub fn drop_old(&mut self, time: Duration) {
        while self.messages.front().is_some_and(|message| message.born().elapsed() > time) {
            self.drop_first();
        }
    }

    fn drop_first(&mut self) {
        if let Some(gone) = self.messages.pop_front() {
            self.bytes -= gone.wire().len();
        }
    }

    pub fn from(&self, number: u64) -> impl Iterator<Item = &Message> {
        let skip = number.saturating_sub(self.first()) as usize;
        self.messages.range(skip.min(self.messages.len())..)
    }
}

impl Topic {
    pub fn new(key: Arc<str>, whole: bool) -> Self {
        let channel = key.strip_prefix(crate::MEMBERS).map_or_else(|| key.clone(), Arc::from);
        Self {
            key,
            channel,
            log: RwLock::new(Log::new(fastrand::u64(1..1 << 40), whole)),
            seats: RwLock::default(),
            next_seat: AtomicU64::new(0),
            ready: tokio::sync::Notify::new(),
        }
    }

    /// Puts it at the end of the log, and tells everyone.
    pub fn publish(&self, draft: Draft, keep: &Keep) -> Place {
        let mut log = self.log.write();
        let place = Place { era: log.era, number: log.next };
        log.push(draft.place(self.channel.clone(), place), keep);
        drop(log);
        self.ring();
        place
    }

    pub fn ring(&self) {
        self.seats.read().values().for_each(|seat| seat.ring());
    }

    pub fn sit(&self, seat: Arc<Seat>) -> u64 {
        let number = self.next_seat.fetch_add(1, Ordering::Relaxed);
        self.seats.write().insert(number, seat);
        number
    }

    /// Whether nobody is left.
    pub fn leave(&self, number: u64) -> bool {
        let mut seats = self.seats.write();
        seats.remove(&number);
        seats.is_empty()
    }

    pub fn listeners(&self) -> usize {
        self.seats.read().len()
    }
}
