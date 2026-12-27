//! Where everything goes through: finds topics, and publishes to them.

#[cfg(feature = "redis")]
use crate::redis::Redis;
use crate::{
    Message, Place, Subscription, check_name, check_topic,
    members::Members,
    message::{Draft, Kind},
    topic::{Keep, Seat, Topic},
};
use ax1s_core::{Error, IntoDuration, IntoSize, Result};
use futures_util::future::{BoxFuture, Either, Ready, ready};
use hashbrown::{DefaultHashBuilder, HashMap};
use parking_lot::RwLock;
use serde::Serialize;
use std::{
    hash::BuildHasher,
    sync::Arc,
    time::{Duration, Instant},
};

const SHARDS: usize = 64;

/// Topics that can be published to and listened to. Cheap to clone: every clone is the same one.
#[derive(Clone)]
pub struct Live {
    pub(crate) hub: Arc<Hub>,
    keep: Keep,
    largest: usize,
}

pub(crate) struct Hub {
    shards: Box<[RwLock<Shard>]>,
    hasher: DefaultHashBuilder,
    pub members: Members,
    #[cfg(feature = "redis")]
    pub redis: Option<Redis>,
}

#[derive(Default)]
struct Shard {
    topics: HashMap<Arc<str>, Arc<Topic>>,
    /// How many topics there may be before those nobody needs are looked for.
    sweep_at: usize,
}

impl Hub {
    pub fn new() -> Self {
        Self {
            shards: (0..SHARDS).map(|_| RwLock::default()).collect(),
            hasher: DefaultHashBuilder::default(),
            members: Members::default(),
            #[cfg(feature = "redis")]
            redis: None,
        }
    }

    #[cfg(feature = "redis")]
    pub fn with(redis: Redis) -> Self {
        Self { redis: Some(redis), ..Self::new() }
    }

    fn shard(&self, key: &str) -> &RwLock<Shard> {
        &self.shards[self.hasher.hash_one(key) as usize % SHARDS]
    }

    pub fn find(&self, key: &str) -> Option<Arc<Topic>> {
        self.shard(key).read().topics.get(key).cloned()
    }

    #[cfg(feature = "redis")]
    pub fn all(&self) -> Vec<Arc<Topic>> {
        let all = self.shards.iter().map(|shard| shard.read().topics.values().cloned().collect());
        all.collect::<Vec<Vec<_>>>().concat()
    }

    fn is_shared(&self) -> bool {
        #[cfg(feature = "redis")]
        return self.redis.is_some();
        #[cfg(not(feature = "redis"))]
        false
    }

    /// Called with the shard locked, so that Redis hears of topics in the order they come and go.
    #[allow(unused_variables)]
    fn tell(&self, key: &Arc<str>, listen: bool) {
        #[cfg(feature = "redis")]
        if let Some(redis) = &self.redis {
            redis.listen(key.clone(), listen);
        }
    }

    fn topic(&self, key: &str, time: Duration) -> Arc<Topic> {
        if let Some(topic) = self.find(key) {
            return topic;
        }
        let mut shard = self.shard(key).write();
        if let Some(topic) = shard.topics.get(key) {
            return topic.clone();
        }
        if shard.topics.len() >= shard.sweep_at.max(64) {
            shard.topics.retain(|key, topic| {
                let used = Arc::strong_count(topic) > 1
                    || topic.listeners() > 0
                    || !self.is_shared() && topic.log.read().last.elapsed() < time;
                if !used {
                    self.tell(key, false);
                }
                used
            });
            shard.sweep_at = shard.topics.len() * 2;
        }
        let key: Arc<str> = key.into();
        let topic = Arc::new(Topic::new(key.clone(), !self.is_shared()));
        shard.topics.insert(key.clone(), topic.clone());
        self.tell(&key, true);
        topic
    }

    /// Forgets a topic nobody listens to, unless what it keeps may still be wanted.
    fn forget(&self, topic: &Arc<Topic>) {
        if !self.is_shared() && !topic.log.read().is_empty() {
            return;
        }
        let mut shard = self.shard(&topic.key).write();
        // One is the map's and one the caller's. Whoever is about to sit down has another.
        if topic.listeners() == 0
            && Arc::strong_count(topic) <= 2
            && shard.topics.get(&topic.key).is_some_and(|known| Arc::ptr_eq(known, topic))
        {
            shard.topics.remove(&topic.key);
            self.tell(&topic.key, false);
        }
    }
}

impl Live {
    /// In the memory of this program. The fastest, and right for one server.
    pub fn memory() -> Self {
        Self::of(Arc::new(Hub::new()))
    }

    fn of(hub: Arc<Hub>) -> Self {
        let keep = Keep { messages: 256, bytes: 1 << 20, time: Duration::from_secs(120) };
        Self { hub, keep, largest: 256 << 10 }
    }

    /// Between all servers that use the same Redis: `redis://host`, or `redis-cluster://one,two`.
    #[cfg(feature = "redis")]
    pub async fn redis(url: &str) -> Result<Self> {
        Redis::connect(url).await.map(Self::of)
    }

    /// How much a topic keeps for those who are slow, or come back after a break. 256 messages
    /// for two minutes, unless you say otherwise.
    pub fn history(mut self, messages: usize, time: impl IntoDuration) -> Self {
        (self.keep.messages, self.keep.time) = (messages.max(1), time.into_duration());
        self
    }

    /// The most memory the history of one topic takes. 1 MB, unless you say otherwise.
    pub fn history_size(mut self, size: impl IntoSize) -> Self {
        self.keep.bytes = size.into_size();
        self
    }

    /// The largest message. 256 KB, unless you say otherwise.
    pub fn max_message(mut self, size: impl IntoSize) -> Self {
        self.largest = size.into_size();
        self
    }

    /// Publishes something to everyone who listens to a topic. It happens when you `.await` it,
    /// and gives the [`Place`] of the message.
    ///
    /// ```
    /// # tokio::runtime::Builder::new_current_thread().build().unwrap().block_on(async {
    /// # let live = ax1s_realtime::Live::memory();
    /// live.publish("board:7", &(12, 30)).name("moved").await?;
    /// # ax1s_core::Result::<()>::Ok(()) }).unwrap();
    /// ```
    pub fn publish(&self, channel: &str, data: &(impl Serialize + ?Sized)) -> Publish<'_> {
        let draft = check_topic(channel).and_then(|()| Draft::new(channel, Kind::Message, data));
        Publish { live: self, channel: channel.into(), draft }
    }

    /// Listens to topics, from now on.
    pub async fn subscribe<'a>(
        &self,
        channels: impl IntoIterator<Item = &'a str>,
    ) -> Result<Subscription> {
        let mut subscription = Subscription::new(self.clone());
        for channel in channels {
            subscription.join(channel).await?;
        }
        Ok(subscription)
    }

    /// Listens to a topic from after a message on, so that nothing is missed in between. If the
    /// topic does not keep it any more, the first update is
    /// [`Update::Missed`](crate::Update::Missed).
    pub async fn subscribe_after(&self, channel: &str, last: Place) -> Result<Subscription> {
        let mut subscription = Subscription::new(self.clone());
        subscription.join_after(channel, last).await?;
        Ok(subscription)
    }

    /// The messages a topic still keeps, the oldest first.
    pub async fn recent(&self, channel: &str) -> Result<Vec<Message>> {
        check_topic(channel)?;
        #[cfg(feature = "redis")]
        if let Some(redis) = &self.hub.redis {
            return redis.recent(channel, self.keep.messages).await;
        }
        let Some(topic) = self.hub.find(channel) else { return Ok(Vec::new()) };
        let mut log = topic.log.write();
        log.drop_old(self.keep.time);
        Ok(log.from(0).cloned().collect())
    }

    /// How many listen to a topic on this server.
    pub fn listeners(&self, channel: &str) -> usize {
        self.hub.find(channel).map_or(0, |topic| topic.listeners())
    }

    pub(crate) fn keep(&self) -> Keep {
        self.keep
    }

    /// Publishes on this server only, where that is everywhere.
    pub(crate) fn publish_here(&self, key: &str, draft: Draft) -> Place {
        self.hub.topic(key, self.keep.time).publish(draft, &self.keep)
    }

    pub(crate) fn sit(&self, key: &str, seat: Arc<Seat>) -> (Arc<Topic>, u64) {
        let topic = self.hub.topic(key, self.keep.time);
        let number = topic.sit(seat);
        (topic, number)
    }

    pub(crate) fn stand(&self, topic: Arc<Topic>, number: u64) {
        if topic.leave(number) {
            self.hub.forget(&topic);
        }
    }

    pub(crate) async fn wait_until_whole(&self, topic: &Topic) -> Result {
        let wait = async {
            loop {
                let ready = topic.ready.notified();
                let mut ready = std::pin::pin!(ready);
                ready.as_mut().enable();
                if topic.log.read().whole {
                    return;
                }
                ready.await;
            }
        };
        if topic.log.read().whole {
            return Ok(());
        }
        let limit = Instant::now() + Duration::from_secs(5);
        tokio::time::timeout_at(limit.into(), wait)
            .await
            .map_err(|_| Error::unavailable("Live updates cannot be reached now."))
    }
}

/// A message on its way. Made by [`Live::publish`].
#[must_use = "it is published when you .await it"]
pub struct Publish<'a> {
    live: &'a Live,
    channel: String,
    draft: Result<Draft>,
}

impl Publish<'_> {
    /// Gives it a name, so that listeners can tell messages apart.
    pub fn name(self, name: &str) -> Self {
        self.with(name, Draft::name)
    }

    /// Says who it is from. A browser cannot say this itself: it is what your route says.
    pub fn from(self, member: &str) -> Self {
        self.with(member, Draft::from)
    }

    fn with(mut self, name: &str, add: impl FnOnce(&mut Draft, &str)) -> Self {
        self.draft = self.draft.and_then(|mut draft| {
            check_name(name)?;
            add(&mut draft, name);
            Ok(draft)
        });
        self
    }
}

impl<'a> IntoFuture for Publish<'a> {
    type Output = Result<Place>;
    type IntoFuture = Either<Ready<Result<Place>>, BoxFuture<'a, Result<Place>>>;

    fn into_future(self) -> Self::IntoFuture {
        let live = self.live;
        let draft = self.draft.and_then(|draft| match draft.len() > live.largest {
            true => Err(Error::too_large("This message is larger than what can be published.")),
            false => Ok(draft),
        });
        let draft = match draft {
            Ok(draft) => draft,
            Err(error) => return Either::Left(ready(Err(error))),
        };
        #[cfg(feature = "redis")]
        if let Some(redis) = &live.hub.redis {
            return Either::Right(Box::pin(async move {
                redis.publish(&self.channel, &draft, &live.keep).await
            }));
        }
        Either::Left(ready(Ok(live.publish_here(&self.channel, draft))))
    }
}
