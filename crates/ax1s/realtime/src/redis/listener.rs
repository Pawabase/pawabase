//! The one connection over which a server hears of messages.

use super::{TOPIC, failed, message};
use crate::{live::Hub, topic::Topic};
use ax1s_core::{Backoff, Error, Result};
use futures_util::{StreamExt, stream};
use redis::{
    Client,
    aio::{PubSubSink, PubSubStream},
};
use std::{
    collections::HashMap,
    sync::{Arc, Weak},
    time::Duration,
};
use tokio::{
    sync::mpsc::UnboundedReceiver,
    time::{interval, sleep, timeout},
};

type Asked = UnboundedReceiver<(Arc<str>, bool)>;

const PATIENCE: Duration = Duration::from_secs(5);

pub async fn run(hub: Weak<Hub>, nodes: Vec<Client>, mut asked: Asked) {
    let backoff = Backoff::new("100ms", "5s");
    let mut tries = 0u32;
    loop {
        let node = &nodes[tries as usize % nodes.len()];
        if hub.strong_count() == 0 {
            return;
        }
        match listen(&hub, node, &mut asked, &mut tries).await {
            Ok(()) => return,
            Err(error) => {
                tries = tries.saturating_add(1);
                let wait = backoff.wait(tries);
                tracing::warn!("live updates lost Redis, and try again in {wait:?}: {error:?}");
                sleep(wait).await;
            }
        }
    }
}

/// Listens until the connection breaks, or until the hub is gone.
async fn listen(hub: &Weak<Hub>, node: &Client, asked: &mut Asked, tries: &mut u32) -> Result {
    let open = timeout(PATIENCE, node.get_async_pubsub()).await.map_err(|_| silent())?;
    let (mut sink, mut messages) = open.map_err(failed)?.split();
    {
        // What was asked while there was no connection is in the hub already.
        while asked.try_recv().is_ok() {}
        let Some(hub) = hub.upgrade() else { return Ok(()) };
        let topics = hub.all();
        topics.iter().for_each(|topic| topic.log.write().whole = false);
        subscribe(&mut sink, topics.iter().map(|topic| &*topic.key)).await?;
        complete(&hub, topics);
    }
    *tries = 0;
    let mut check = interval(Duration::from_secs(15));
    loop {
        tokio::select! {
            biased;
            first = asked.recv() => {
                let Some(first) = first else { return Ok(()) };
                change(hub, &mut sink, first, asked).await?;
            }
            message = messages.next() => {
                let Some(message) = message else { return Err(silent()) };
                hear(hub, &message, &mut messages);
            }
            _ = check.tick() => {
                let ping = timeout(PATIENCE, sink.ping::<redis::Value>()).await;
                ping.map_err(|_| silent())?.map_err(failed)?;
            }
        }
    }
}

fn silent() -> Error {
    Error::unavailable("Redis does not answer.")
}

async fn subscribe(sink: &mut PubSubSink, topics: impl Iterator<Item = &str>) -> Result {
    let names: Vec<String> = topics.map(|topic| format!("{TOPIC}{topic}")).collect();
    for some in names.chunks(1000) {
        let done = timeout(PATIENCE, sink.subscribe(some)).await;
        done.map_err(|_| silent())?.map_err(failed)?;
    }
    Ok(())
}

/// Takes everything that was asked by now, so that a thousand new topics are one call.
async fn change(
    hub: &Weak<Hub>,
    sink: &mut PubSubSink,
    first: (Arc<str>, bool),
    asked: &mut Asked,
) -> Result {
    let mut last: HashMap<Arc<str>, bool> = HashMap::from([first]);
    while last.len() < 10_000
        && let Ok((topic, listen)) = asked.try_recv()
    {
        last.insert(topic, listen);
    }
    let gone: Vec<String> =
        last.iter().filter(|(_, on)| !**on).map(|(topic, _)| format!("{TOPIC}{topic}")).collect();
    for some in gone.chunks(1000) {
        let done = timeout(PATIENCE, sink.unsubscribe(some)).await;
        done.map_err(|_| silent())?.map_err(failed)?;
    }
    subscribe(sink, last.iter().filter(|(_, on)| **on).map(|(topic, _)| &**topic)).await?;
    if let Some(hub) = hub.upgrade() {
        let on = last.into_iter().filter(|(_, on)| *on);
        complete(&hub, on.filter_map(|(topic, _)| hub.find(&topic)).collect());
    }
    Ok(())
}

/// Hands out a message, and those that came with it.
fn hear(hub: &Weak<Hub>, first: &redis::Msg, more: &mut PubSubStream) {
    let Some(hub) = hub.upgrade() else { return };
    hand_out(&hub, first);
    for _ in 0..256 {
        match futures_util::FutureExt::now_or_never(more.next()) {
            Some(Some(message)) => hand_out(&hub, &message),
            _ => return,
        }
    }
}

fn hand_out(hub: &Arc<Hub>, message: &redis::Msg) {
    let topic = message.get_channel_name().strip_prefix(TOPIC).and_then(|name| hub.find(name));
    let Some(topic) = topic else { return };
    let Some(message) = std::str::from_utf8(message.get_payload_bytes()).ok().and_then(|text| {
        let mut lines = text.splitn(3, '\n');
        let (id, era, body) = (lines.next()?, lines.next()?, lines.next()?);
        self::message(&topic.channel, u64::from_str_radix(era, 16).ok()?, id, body, None)
    }) else {
        tracing::warn!("a live message cannot be read, from another version?");
        return;
    };
    let place = message.place();
    let mut log = topic.log.write();
    if !log.whole {
        if log.early.len() >= 4096 {
            // It takes too long. What Redis still keeps will be fetched, and a gap is told.
            log.early.clear();
        }
        log.early.push(message);
        return;
    }
    if place.era == log.era && place.number < log.next {
        return; // It was fetched already.
    }
    let starts = place.era != log.era && place.number == 1;
    if starts {
        log.restart(place);
    }
    if place.era == log.era && place.number == log.next {
        log.push(message, &KEEP);
        drop(log);
        topic.ring();
        return;
    }
    // Something is missing. Until it is here, what comes waits.
    log.whole = false;
    log.early.push(message);
    drop(log);
    complete(hub, vec![topic]);
}

/// What a server has at hand of each topic. Redis keeps what was asked for.
const KEEP: crate::topic::Keep =
    crate::topic::Keep { messages: 1024, bytes: 4 << 20, time: Duration::from_secs(120) };

/// Fetches what these topics lack, a few at a time.
fn complete(hub: &Arc<Hub>, topics: Vec<Arc<Topic>>) {
    if topics.is_empty() {
        return;
    }
    let hub = Arc::downgrade(hub);
    tokio::spawn(async move {
        let all = stream::iter(topics).for_each_concurrent(64, |topic| {
            let hub = hub.clone();
            async move {
                let backoff = Backoff::new("100ms", "5s");
                for tries in 1.. {
                    let Some(hub) = hub.upgrade() else { return };
                    let Some(redis) = &hub.redis else { return };
                    // Nobody listens any more, or it was fetched by another turn.
                    if topic.listeners() == 0 && Arc::strong_count(&topic) == 1 {
                        return;
                    }
                    match redis.complete(&topic).await {
                        Ok(()) => return,
                        Err(error) => tracing::warn!("cannot load a live topic: {error}"),
                    }
                    drop(hub);
                    sleep(backoff.wait(tries)).await;
                }
            }
        });
        all.await;
    });
}
