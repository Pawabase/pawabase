//! Someone who listens, to one topic or to many.

use crate::{
    Live, Message, Place,
    topic::{Mailbox, Seat, Topic},
};
use ax1s_core::{Error, Result};
use futures_core::Stream;
use std::{
    collections::VecDeque,
    pin::Pin,
    sync::{Arc, atomic::Ordering},
    task::{Context, Poll},
};

/// How much one listener takes from a topic before the next topic has its turn.
const TURN: usize = 256;

/// What someone who listens gets.
#[derive(Debug, Clone)]
pub enum Update {
    /// A message, or someone who came or went.
    Message(Message),
    /// Messages were lost: this listener was slower, or away for longer, than the topic keeps
    /// them. Load what you show anew. What comes next is complete again.
    Missed(Arc<str>),
}

/// Topics that are listened to. Dropping it leaves them.
///
/// ```
/// # tokio::runtime::Builder::new_current_thread().build().unwrap().block_on(async {
/// use ax1s_realtime::{Live, Update};
///
/// let live = Live::memory();
/// let mut prices = live.subscribe(["prices"]).await?;
///
/// live.publish("prices", &42).await?;
///
/// if let Update::Message(message) = prices.next().await {
///     assert_eq!(message.json::<u32>()?, 42);
/// }
/// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
/// ```
pub struct Subscription {
    live: Live,
    mailbox: Arc<Mailbox>,
    joined: Vec<Option<Joined>>,
    /// Topics with news that did not fit in one turn, or whose turn is still to come.
    turns: VecDeque<usize>,
    waiting: VecDeque<Update>,
}

struct Joined {
    topic: Arc<Topic>,
    seat: Arc<Seat>,
    number: u64,
    /// The next message to read.
    at: Place,
    lost: bool,
}

/// What [`Subscription::poll_read`] finds, without a copy.
pub(crate) enum Found<'a> {
    Message(&'a Message),
    Missed(&'a Arc<str>),
}

impl Subscription {
    pub(crate) fn new(live: Live) -> Self {
        Self {
            live,
            mailbox: Arc::default(),
            joined: Vec::new(),
            turns: VecDeque::new(),
            waiting: VecDeque::new(),
        }
    }

    /// Listens to one more topic, from now on. Does nothing if it does already.
    pub async fn join(&mut self, channel: &str) -> Result<Place> {
        crate::check_topic(channel)?;
        self.sit(channel, None).await
    }

    /// Listens to one more topic, from after this message on.
    pub async fn join_after(&mut self, channel: &str, last: Place) -> Result<Place> {
        crate::check_topic(channel)?;
        self.sit(channel, Some(last)).await
    }

    /// Also hears who comes to a topic and goes. See [`Live::enter`].
    pub async fn watch_members(&mut self, channel: &str) -> Result {
        crate::check_topic(channel)?;
        self.sit(&crate::members_key(channel), None).await.map(drop)
    }

    /// Stops listening to a topic.
    pub fn leave(&mut self, channel: &str) {
        for key in [channel, &crate::members_key(channel)] {
            let index = self.find(key);
            if let Some(joined) = index.and_then(|index| self.joined[index].take()) {
                self.live.stand(joined.topic, joined.number);
            }
        }
    }

    /// How many topics it listens to.
    pub fn len(&self) -> usize {
        self.joined
            .iter()
            .flatten()
            .filter(|joined| joined.topic.key == joined.topic.channel)
            .count()
    }

    /// Whether it listens to nothing.
    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    #[cfg(feature = "http")]
    pub(crate) fn is_of(&self, live: &Live) -> bool {
        Arc::ptr_eq(&self.live.hub, &live.hub)
    }

    /// Whether messages were lost before what is read next. Asking takes the news away.
    #[cfg(feature = "http")]
    pub(crate) fn take_lost(&mut self, topic: &str) -> bool {
        let joined = self.find(topic).and_then(|index| self.joined[index].as_mut());
        joined.is_some_and(|joined| std::mem::take(&mut joined.lost))
    }

    /// The last message that was read from a topic, to go on from later.
    pub fn place(&self, channel: &str) -> Option<Place> {
        let at = self.joined[self.find(channel)?].as_ref()?.at;
        Some(Place { era: at.era, number: at.number - 1 })
    }

    fn find(&self, key: &str) -> Option<usize> {
        self.joined.iter().position(|joined| joined.as_ref().is_some_and(|j| &*j.topic.key == key))
    }

    async fn sit(&mut self, key: &str, last: Option<Place>) -> Result<Place> {
        if let Some(index) = self.find(key) {
            return Ok(self.joined[index].as_ref().map(|j| j.at).map_or(NOWHERE, before));
        }
        let index = self.joined.iter().position(Option::is_none).unwrap_or(self.joined.len());
        let seat =
            Arc::new(Seat { news: Default::default(), index, mailbox: self.mailbox.clone() });
        let (topic, number) = self.live.sit(key, seat.clone());
        // Kept before the wait, so that leaving is not forgotten when the wait is given up.
        let joined = Joined { topic: topic.clone(), seat, number, at: NOWHERE, lost: false };
        match self.joined.get_mut(index) {
            Some(place) => *place = Some(joined),
            None => self.joined.push(Some(joined)),
        }
        if let Err(error) = self.live.wait_until_whole(&topic).await {
            self.joined[index] = None;
            self.live.stand(topic, number);
            return Err(error);
        }

        let keep = self.live.keep();
        let mut log = topic.log.write();
        let now = Place { era: log.era, number: log.next };
        let (at, lost) = match last {
            None => (now, false),
            Some(last) => {
                log.drop_old(keep.time);
                let next = last.number.saturating_add(1);
                let known = last.era == log.era && (log.first()..=log.next).contains(&next);
                (if known { Place { number: next, ..now } } else { now }, !known)
            }
        };
        drop(log);
        let Some(joined) = &mut self.joined[index] else {
            return Err(Error::internal("A topic was left while it was joined."));
        };
        (joined.at, joined.lost) = (at, lost);
        // For what is to catch up on, and for what came since the seat was taken.
        joined.seat.ring();
        Ok(before(at))
    }

    /// Reads everything new, in turns, until `take` has enough and says `false`.
    pub(crate) fn poll_read(
        &mut self,
        cx: &mut Context<'_>,
        mut take: impl FnMut(Found<'_>) -> bool,
    ) -> Poll<()> {
        self.mailbox.waker.register(cx.waker());
        let mut found = false;
        loop {
            self.turns.extend(self.mailbox.news.lock().drain(..));
            let Some(index) = self.turns.pop_front() else {
                return if found { Poll::Ready(()) } else { Poll::Pending };
            };
            let Some(joined) = &mut self.joined[index] else { continue };
            // First the flag, then the log: what is published in between sets it again.
            joined.seat.news.store(false, Ordering::Release);
            let (more, enough) = joined.read(&mut found, &mut take);
            if more && !joined.seat.news.swap(true, Ordering::AcqRel) {
                self.turns.push_back(index);
            }
            if enough {
                // The rest is still in `turns` or in the log, for the next time.
                return Poll::Ready(());
            }
        }
    }

    /// The next update. It never ends by itself.
    pub async fn next(&mut self) -> Update {
        std::future::poll_fn(|cx| self.poll_next_update(cx)).await
    }

    fn poll_next_update(&mut self, cx: &mut Context<'_>) -> Poll<Update> {
        if self.waiting.is_empty() {
            let mut waiting = std::mem::take(&mut self.waiting);
            let _ = self.poll_read(cx, |found| {
                waiting.push_back(match found {
                    Found::Message(message) => Update::Message(message.clone()),
                    Found::Missed(channel) => Update::Missed(channel.clone()),
                });
                waiting.len() < TURN
            });
            self.waiting = waiting;
        }
        self.waiting.pop_front().map_or(Poll::Pending, Poll::Ready)
    }
}

impl Joined {
    /// Reads one turn. Whether there is more, and whether the reader had enough.
    fn read(&mut self, found: &mut bool, take: &mut impl FnMut(Found<'_>) -> bool) -> (bool, bool) {
        let log = self.topic.log.read();
        if self.at == NOWHERE {
            return (false, false);
        }
        if self.at.era != log.era {
            // The topic started anew. If its start is still there, nothing was lost.
            self.lost |= log.first() > 1;
            self.at = Place { era: log.era, number: log.first() };
        } else if self.at.number < log.first() {
            self.lost = true;
            self.at.number = log.first();
        }
        if std::mem::take(&mut self.lost) {
            *found = true;
            if !take(Found::Missed(&self.topic.channel)) {
                return (true, true);
            }
        }
        for message in log.from(self.at.number).take(TURN) {
            *found = true;
            self.at.number += 1;
            if !take(Found::Message(message)) {
                return (self.at.number < log.next, true);
            }
        }
        (self.at.number < log.next, false)
    }
}

const NOWHERE: Place = Place { era: 0, number: 0 };

fn before(at: Place) -> Place {
    Place { number: at.number.saturating_sub(1), ..at }
}

impl Stream for Subscription {
    type Item = Update;

    fn poll_next(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<Option<Update>> {
        self.poll_next_update(cx).map(Some)
    }
}

impl Drop for Subscription {
    fn drop(&mut self) {
        for joined in self.joined.drain(..).flatten() {
            self.live.stand(joined.topic, joined.number);
        }
    }
}
