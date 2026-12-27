//! In Redis. Every call is one round trip; the connection is shared and comes back by itself.

use super::{
    link::{Link, Patience},
    not_a_number,
};
use crate::{
    store::{Answer, Item, Store},
    text::millis,
};
use ax1s_core::{Error, Result};
use redis::{AsyncCommands, RedisError, Script, ScriptInvocation};
use std::{borrow::Cow, sync::Arc, time::Duration};

/// Keeps a value with its tags. A tag is a sorted set of keys, by when each expires, so that the
/// keys that are gone can be cut off its front every time.
const SET: &str = r"
local keep = tonumber(ARGV[2])
local options = {ARGV[1]}
if keep > 0 then options = {ARGV[1], 'PX', ARGV[2]} end
if ARGV[3] == '1' then table.insert(options, 'NX') end
if not redis.call('SET', KEYS[1], unpack(options)) then return 0 end
local time = redis.call('TIME')
local now = time[1] * 1000 + math.floor(time[2] / 1000)
for i = 2, #KEYS do
  redis.call('ZREMRANGEBYSCORE', KEYS[i], '-inf', now)
  if keep > 0 then
    redis.call('ZADD', KEYS[i], string.format('%.0f', now + keep), KEYS[1])
  else
    redis.call('ZADD', KEYS[i], '+inf', KEYS[1])
  end
  local last = redis.call('ZRANGE', KEYS[i], -1, -1, 'WITHSCORES')[2]
  if last == 'inf' then
    redis.call('PERSIST', KEYS[i])
  else
    redis.call('PEXPIREAT', KEYS[i], string.format('%.0f', tonumber(last)))
  end
end
return 1";

const INCREMENT: &str = r"
if redis.call('EXISTS', KEYS[1]) == 1 then return redis.call('INCRBY', KEYS[1], ARGV[1]) end
if tonumber(ARGV[2]) > 0 then
  redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[2])
else
  redis.call('SET', KEYS[1], ARGV[1])
end
return redis.call('INCRBY', KEYS[1], 0)";

const REMOVE_IF: &str = r"
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('UNLINK', KEYS[1]) end
return 0";

const REMOVE_TAG: &str = r"
local keys = redis.call('ZRANGE', KEYS[1], 0, -1)
for i = 1, #keys, 1000 do
  redis.call('UNLINK', unpack(keys, i, math.min(i + 999, #keys)))
end
redis.call('UNLINK', KEYS[1])";

pub(crate) struct RedisStore {
    connection: Link,
    set: Script,
    increment: Script,
    remove_if: Script,
    remove_tag: Script,
}

impl RedisStore {
    pub async fn connect(url: &str) -> Result<Self> {
        // A program with two libraries of encryption, or none chosen, would panic. One that was
        // chosen already stays.
        #[cfg(feature = "tls")]
        #[allow(deprecated)] // `ring` builds everywhere without other tools.
        let _ = rustls::crypto::ring::default_provider().install_default();
        // A cache that is slow to give up is worse than none.
        let second = Duration::from_secs(1);
        let patience = Patience { connect: second, answer: second, retries: 1 };
        let connection = Link::open(url, patience).await.map_err(failed)?;
        Ok(Self {
            connection,
            set: Script::new(SET),
            increment: Script::new(INCREMENT),
            remove_if: Script::new(REMOVE_IF),
            remove_tag: Script::new(REMOVE_TAG),
        })
    }

    fn keys<'a>(&self, keys: &[&'a str]) -> Vec<Cow<'a, str>> {
        keys.iter().map(|key| self.connection.key(key)).collect()
    }

    /// The call that keeps an item with its tags, or only if it is new.
    fn tagged<'a>(&'a self, item: &'a Item<'_>, only_new: bool) -> ScriptInvocation<'a> {
        let mut call = self.set.key(self.connection.key(item.key));
        for tag in item.tags {
            call.key(self.connection.key(tag));
        }
        call.arg(&*item.value).arg(item.keep.map_or(0, millis)).arg(only_new as u8);
        call
    }
}

/// `SET` with its time, without tags.
fn plain(link: &Link, item: &Item<'_>) -> redis::Cmd {
    let mut command = redis::cmd("SET");
    command.arg(link.key(item.key)).arg(&*item.value);
    if let Some(keep) = item.keep {
        command.arg("PX").arg(millis(keep));
    }
    command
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

impl Store for RedisStore {
    fn get<'a>(&'a self, key: &'a str) -> Answer<'a, Option<Arc<str>>> {
        Box::pin(async move {
            let text: Option<String> =
                self.connection.clone().get(self.connection.key(key)).await.map_err(failed)?;
            Ok(text.map(Into::into))
        })
    }

    fn get_many<'a>(&'a self, keys: &'a [&'a str]) -> Answer<'a, Vec<Option<Arc<str>>>> {
        Box::pin(async move {
            let texts: Vec<Option<String>> =
                self.connection.clone().mget(self.keys(keys)).await.map_err(failed)?;
            Ok(texts.into_iter().map(|text| text.map(Into::into)).collect())
        })
    }

    fn set<'a>(&'a self, items: &'a [Item<'a>]) -> Answer<'a> {
        Box::pin(async move {
            let mut connection = self.connection.clone();
            if let [item] = items {
                let kept = if item.tags.is_empty() {
                    plain(&self.connection, item).query_async(&mut connection).await
                } else {
                    self.tagged(item, false).invoke_async(&mut connection).await
                };
                return kept.map_err(failed);
            }
            let mut pipeline = redis::pipe();
            if items.iter().any(|item| !item.tags.is_empty()) {
                pipeline.load_script(&self.set).ignore();
            }
            for item in items {
                if item.tags.is_empty() {
                    pipeline.add_command(plain(&self.connection, item)).ignore();
                } else {
                    pipeline.invoke_script(&self.tagged(item, false)).ignore();
                }
            }
            pipeline.query_async(&mut connection).await.map_err(failed)
        })
    }

    fn add<'a>(&'a self, item: Item<'a>) -> Answer<'a, bool> {
        Box::pin(async move {
            if !item.tags.is_empty() {
                let call = self.tagged(&item, true);
                return call.invoke_async(&mut self.connection.clone()).await.map_err(failed);
            }
            let mut command = plain(&self.connection, &item);
            let done: Option<String> = command
                .arg("NX")
                .query_async(&mut self.connection.clone())
                .await
                .map_err(failed)?;
            Ok(done.is_some())
        })
    }

    fn increment<'a>(&'a self, key: &'a str, by: i64, keep: Option<Duration>) -> Answer<'a, i64> {
        Box::pin(async move {
            let mut call = self.increment.key(self.connection.key(key));
            call.arg(by).arg(keep.map_or(0, millis));
            let sum = call.invoke_async(&mut self.connection.clone()).await;
            sum.map_err(|error: RedisError| {
                let text = error.to_string();
                if text.contains("not an integer") || text.contains("overflow") {
                    not_a_number(key).because(error)
                } else {
                    failed(error)
                }
            })
        })
    }

    fn remove<'a>(&'a self, keys: &'a [&'a str]) -> Answer<'a, u64> {
        Box::pin(
            async move { self.connection.clone().unlink(self.keys(keys)).await.map_err(failed) },
        )
    }

    fn remove_if<'a>(&'a self, key: &'a str, value: &'a str) -> Answer<'a, bool> {
        Box::pin(async move {
            let mut call = self.remove_if.key(self.connection.key(key));
            call.arg(value);
            call.invoke_async(&mut self.connection.clone()).await.map_err(failed)
        })
    }

    fn remove_tag<'a>(&'a self, tag: &'a str) -> Answer<'a> {
        Box::pin(async move {
            let call = self.remove_tag.key(self.connection.key(tag));
            call.invoke_async(&mut self.connection.clone()).await.map_err(failed)
        })
    }

    fn clear<'a>(&'a self, prefix: &'a str) -> Answer<'a> {
        Box::pin(async move {
            if prefix.is_empty() {
                return Err(Error::invalid(
                    "Without a prefix this would empty all of Redis. Give the cache a prefix.",
                ));
            }
            let mut connection = self.connection.clone();
            let pattern = pattern(&connection.key(prefix));
            let mut cursor = 0u64;
            loop {
                let mut command = redis::cmd("SCAN");
                command.arg(cursor).arg("MATCH").arg(&pattern).arg("COUNT").arg(1000);
                let (next, keys) = connection.scan(command).await.map_err(failed)?;
                if !keys.is_empty() {
                    let _: u64 = connection.unlink(keys).await.map_err(failed)?;
                }
                if next == 0 {
                    return Ok(());
                }
                cursor = next;
            }
        })
    }
}

/// Everything that begins with this, with the signs that mean something to Redis made harmless.
fn pattern(prefix: &str) -> String {
    let mut pattern = String::with_capacity(prefix.len() + 1);
    for letter in prefix.chars() {
        if matches!(letter, '*' | '?' | '[' | ']' | '\\' | '^') {
            pattern.push('\\');
        }
        pattern.push(letter);
    }
    pattern.push('*');
    pattern
}
