//! Who is in a topic, over all servers.
//!
//! Every server writes down its own members and says every ten seconds that it is alive. What a
//! server leaves behind that is not, the others clean up.

use super::{TOPIC, fresh, key};
use crate::{Member, live::Hub, members_key};
use ax1s_core::Result;
use redis::{Script, ScriptInvocation};
use std::{
    sync::{Arc, Weak},
    time::Duration,
};
use tokio::{
    sync::{mpsc::UnboundedReceiver, oneshot},
    time::{Instant, MissedTickBehavior, interval_at},
};

/// Someone came to this server or left it.
pub struct News {
    pub channel: Arc<str>,
    pub comes: bool,
    pub member: Member,
    pub body: Vec<u8>,
    pub done: oneshot::Sender<Result>,
}

const BEAT: Duration = Duration::from_secs(10);

pub fn keys<'a>(script: &'a Script, channel: &str) -> ScriptInvocation<'a> {
    let topic = members_key(channel);
    let mut call = script.key(key(channel, "who"));
    call.key(key(channel, "times")).key(key(&topic, "numbers")).key(key(&topic, "log"));
    call
}

/// One after the other, so that coming and going cannot overtake each other.
pub async fn run(hub: Weak<Hub>, mut news: UnboundedReceiver<News>) {
    let mut beat = interval_at(Instant::now() + BEAT, BEAT);
    beat.set_missed_tick_behavior(MissedTickBehavior::Delay);
    loop {
        tokio::select! {
            one = news.recv() => {
                let Some(one) = one else { return };
                let Some(hub) = hub.upgrade() else { return };
                let result = tell(&hub, &one).await;
                if let Err(error) = &result {
                    tracing::warn!("cannot say who is in {}: {error}", one.channel);
                }
                let _ = one.done.send(result);
            }
            _ = beat.tick() => {
                let Some(hub) = hub.upgrade() else { return };
                if let Err(error) = repeat(&hub).await {
                    tracing::warn!("cannot say who is here: {error}");
                }
            }
        }
    }
}

async fn tell(hub: &Hub, news: &News) -> Result {
    let Some(redis) = &hub.redis else { return Ok(()) };
    let script = if news.comes { &redis.enter } else { &redis.leave };
    let mut call = keys(script, &news.channel);
    call.arg(&redis.server).arg(format!("{TOPIC}{}", members_key(&news.channel))).arg(fresh());
    call.arg(&news.member.id);
    if news.comes {
        call.arg(news.member.info.get()).arg(&news.body);
    }
    redis.call(call).await
}

/// Says again who is here: Redis may have lost it, or another server may have thought this one
/// was gone.
async fn repeat(hub: &Hub) -> Result {
    let Some(redis) = &hub.redis else { return Ok(()) };
    redis.servers(true).await?;
    for channel in hub.members.channels() {
        for some in hub.members.of(&channel).chunks(500) {
            let mut call = keys(&redis.enter, &channel);
            call.arg(&redis.server).arg(format!("{TOPIC}{}", members_key(&channel))).arg(fresh());
            for member in some {
                let body = format!("joined\n\n\n{}", serde_json::to_string(member)?);
                call.arg(&member.id).arg(member.info.get()).arg(body);
            }
            redis.call::<()>(call).await?;
        }
        // Cleans up after servers that are gone.
        redis.members(&channel).await?;
    }
    Ok(())
}
