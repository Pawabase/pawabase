//! Between servers, over Redis.
//!
//! Redis gives every message its number and keeps the history. Each server listens to the topics
//! its own people listen to, over one connection, and has the same log as with [`Live::memory`]. The
//! numbers show when something is missing: after a break, only that is fetched.
//!
//! [`Live::memory`]: crate::Live::memory

mod link;
mod listener;
mod people;
mod scripts;

use crate::{
    Kind, Member, Message, Place,
    live::Hub,
    members_key,
    message::Draft,
    topic::{Keep, Topic},
};
use ax1s_core::{Error, Id, Result};
use link::{Link, Patience, cluster};
use people::News;
use redis::{RedisError, Script, ScriptInvocation};
use std::{
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::sync::{mpsc, oneshot};

pub(crate) struct Redis {
    link: Link,
    /// Of this server, new each time it starts.
    server: String,
    topics: mpsc::UnboundedSender<(Arc<str>, bool)>,
    people: mpsc::UnboundedSender<News>,
    publish: Script,
    load: Script,
    enter: Script,
    leave: Script,
    members: Script,
    alive: Script,
}

const SERVERS: &str = "ax1s:live:servers";
const TOPIC: &str = "ax1s:live:";

/// `numbers` or `log` of a topic. The braces keep all of a topic in one slot of a cluster.
fn key(topic: &str, part: &str) -> String {
    match topic.strip_prefix(crate::MEMBERS) {
        Some(channel) => format!("ax1s:live:{{{channel}}}:members:{part}"),
        None => format!("ax1s:live:{{{topic}}}:{part}"),
    }
}

fn fresh() -> String {
    format!("{:x}", fastrand::u64(1..1 << 40))
}

impl Redis {
    pub async fn connect(url: &str) -> Result<Arc<Hub>> {
        // A program with two libraries of encryption, or none chosen, would panic. One that was
        // chosen already stays.
        #[cfg(feature = "tls")]
        #[allow(deprecated)] // `ring` builds everywhere without other tools.
        let _ = rustls::crypto::ring::default_provider().install_default();
        let wait = Duration::from_secs(5);
        let patience = Patience { connect: wait, answer: wait, retries: 2 };
        let link = Link::open(url, patience).await.map_err(failed)?;
        let (topics, asked) = mpsc::unbounded_channel();
        let (people, news) = mpsc::unbounded_channel();
        let redis = Self {
            link,
            server: Id::new().to_string(),
            topics,
            people,
            publish: Script::new(&scripts::publish()),
            load: Script::new(scripts::LOAD),
            enter: Script::new(&scripts::enter()),
            leave: Script::new(&scripts::leave()),
            members: Script::new(&scripts::members()),
            alive: Script::new(scripts::ALIVE),
        };
        redis.servers(true).await?;
        let nodes = cluster(url).unwrap_or_else(|| vec![url.into()]);
        let nodes = nodes.into_iter().map(redis::Client::open).collect::<Result<_, _>>();
        let nodes: Vec<redis::Client> = nodes.map_err(failed)?;
        let hub = Arc::new(Hub::with(redis));
        // Both end when the hub is gone: it holds the other ends of their queues.
        tokio::spawn(listener::run(Arc::downgrade(&hub), nodes, asked));
        tokio::spawn(people::run(Arc::downgrade(&hub), news));
        Ok(hub)
    }

    /// Begins or ends listening to a topic.
    pub fn listen(&self, topic: Arc<str>, listen: bool) {
        // It only fails while the program ends.
        let _ = self.topics.send((topic, listen));
    }

    pub async fn publish(&self, channel: &str, draft: &Draft, keep: &Keep) -> Result<Place> {
        let mut call = self.publish.key(key(channel, "numbers"));
        call.key(key(channel, "log"))
            .arg(format!("{TOPIC}{channel}"))
            .arg(fresh())
            .arg(keep.messages)
            .arg(keep.time.as_millis().max(1) as u64)
            .arg(draft.body());
        self.call::<String>(call).await?.parse()
    }

    async fn call<T: redis::FromRedisValue>(&self, call: ScriptInvocation<'_>) -> Result<T> {
        call.invoke_async(&mut self.link.clone()).await.map_err(failed)
    }

    /// What Redis keeps of a topic: its place, and the messages, the oldest first.
    async fn load(&self, topic: &str, channel: &Arc<str>, most: usize) -> Result<Kept> {
        let mut call = self.load.key(key(topic, "numbers"));
        call.key(key(topic, "log")).arg(most);
        type Entry = (String, Vec<String>);
        let (era, number, now, entries): (String, u64, u64, Vec<Entry>) = self.call(call).await?;
        let Ok(era) = u64::from_str_radix(&era, 16) else { return Ok(Kept::default()) };
        let messages = entries
            .iter()
            .rev()
            .filter_map(|(id, fields)| message(channel, era, id, fields.get(1)?, Some(now)));
        Ok(Kept { place: Some(Place { era, number: number + 1 }), messages: messages.collect() })
    }

    pub async fn recent(&self, channel: &str, most: usize) -> Result<Vec<Message>> {
        self.load(channel, &channel.into(), most).await.map(|kept| kept.messages)
    }

    /// Fetches what is missing from the log of a topic.
    async fn complete(&self, topic: &Topic) -> Result {
        let kept = self.load(&topic.key, &topic.channel, 1024).await?;
        let keep = Keep { messages: 1024, bytes: 4 << 20, time: Duration::from_secs(120) };
        let mut log = topic.log.write();
        if let Some(place) = kept.place {
            let first = kept.messages.first().map_or(place.number, |m| m.place().number);
            if log.era != place.era || log.next < first {
                log.restart(Place { number: first, ..place });
            }
        }
        let early = std::mem::take(&mut log.early);
        for message in kept.messages.into_iter().chain(early) {
            let place = message.place();
            if place.era != log.era {
                log.restart(place);
            }
            if place.number >= log.next {
                // A gap here is one Redis has too. Whoever stood before it is told.
                if place.number > log.next {
                    log.restart(place);
                }
                log.push(message, &keep);
            }
        }
        log.whole = true;
        drop(log);
        topic.ready.notify_waiters();
        topic.ring();
        Ok(())
    }

    /// Every server that is alive, after saying that this one is.
    async fn servers(&self, me: bool) -> Result<Vec<String>> {
        let mut call = self.alive.key(SERVERS);
        call.arg(if me { self.server.as_str() } else { "" });
        self.call(call).await
    }

    pub async fn members(&self, channel: &str) -> Result<Vec<Member>> {
        let servers = self.servers(true).await?;
        let mut call = people::keys(&self.members, channel);
        call.arg(format!("{TOPIC}{}", members_key(channel))).arg(fresh()).arg(servers);
        let all: Vec<(String, String)> = self.call(call).await?;
        let mut members: Vec<Member> = all
            .into_iter()
            .filter_map(|(id, info)| Some(Member { id, info: serde_json::from_str(&info).ok()? }))
            .collect();
        // The same person can be on two servers.
        members.sort_by(|a, b| a.id.cmp(&b.id));
        members.dedup_by(|a, b| a.id == b.id);
        Ok(members)
    }

    pub fn tell_members(
        &self,
        channel: Arc<str>,
        kind: Kind,
        member: Member,
        body: Vec<u8>,
    ) -> oneshot::Receiver<Result> {
        let (done, answer) = oneshot::channel();
        let _ = self.people.send(News { channel, comes: kind == Kind::Joined, member, body, done });
        answer
    }
}

#[derive(Default)]
struct Kept {
    place: Option<Place>,
    messages: Vec<Message>,
}

/// Reads a message with the id `number-milliseconds`. `now` tells how old it is.
fn message(
    channel: &Arc<str>,
    era: u64,
    id: &str,
    body: &str,
    now: Option<u64>,
) -> Option<Message> {
    let (number, time) = id.split_once('-')?;
    let age = now.map_or(0, |now| now.saturating_sub(time.parse().unwrap_or(now)));
    let born = Instant::now();
    let born = born.checked_sub(Duration::from_millis(age)).unwrap_or(born);
    let place = Place { era, number: number.parse().ok()? };
    Some(Draft::read(channel, body)?.born(channel.clone(), place, born))
}

fn failed(error: RedisError) -> Error {
    let unreachable = error.is_io_error()
        || error.is_timeout()
        || error.is_connection_dropped()
        || error.is_connection_refusal();
    if unreachable {
        Error::unavailable("Redis cannot be reached.").because(error)
    } else {
        error.into()
    }
}
