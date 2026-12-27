//! A store in Redis. Each record is a hash, and each owner has a set with the names of theirs.

mod link;

use super::{Answer, Backend, FOREVER, Record, now};
use ax1s_core::{Error, Result};
use futures_util::future::try_join_all;
use link::{Link, Patience};
use redis::{AsyncCommands, FromRedisValue, Script, ScriptInvocation};
use std::time::Duration;

/// Values: how (`add`, `put` or `swap`), owner, data, version, milliseconds left or 0.
const WRITE: &str = r"
local version = redis.call('HGET', KEYS[1], 'version')
if ARGV[1] == 'add' and version then return 0 end
if ARGV[1] == 'swap' and tonumber(version or -1) ~= tonumber(ARGV[4]) - 1 then return 0 end
redis.call('HSET', KEYS[1], 'owner', ARGV[2], 'data', ARGV[3], 'version', ARGV[4])
if ARGV[5] == '0' then redis.call('PERSIST', KEYS[1])
else redis.call('PEXPIRE', KEYS[1], ARGV[5]) end
return 1";

const GET: &str = r"
local found = redis.call('HMGET', KEYS[1], 'owner', 'data', 'version')
if not found[3] then return false end
local left = redis.call('PTTL', KEYS[1])
if ARGV[1] == 'take' then redis.call('DEL', KEYS[1]) end
return {found[1], found[2], tonumber(found[3]), left}";

/// Values: milliseconds until the count starts again.
const HIT: &str = r"
local count = redis.call('HINCRBY', KEYS[1], 'version', 1)
if count == 1 then
  redis.call('HSET', KEYS[1], 'owner', '', 'data', '0')
  redis.call('PEXPIRE', KEYS[1], ARGV[1])
end
return {count, redis.call('PTTL', KEYS[1])}";

/// The set stays as long as the last thing in it. Values: name, milliseconds or 0 for ever.
const OWN: &str = r"
local before = redis.call('PTTL', KEYS[1])
redis.call('SADD', KEYS[1], ARGV[1])
local left = tonumber(ARGV[2])
if left == 0 or before == -1 then redis.call('PERSIST', KEYS[1])
elseif left > before then redis.call('PEXPIRE', KEYS[1], left) end";

pub(super) struct Redis {
    link: Link,
    write: Script,
    get: Script,
    hit: Script,
    own: Script,
}

fn key(name: &str) -> String {
    format!("ax1s_auth:{name}")
}

fn owned(owner: &str) -> String {
    format!("ax1s_auth_of:{owner}")
}

fn failed(error: redis::RedisError) -> Error {
    Error::unavailable("Redis did not answer.").because(error)
}

/// Milliseconds left, 0 for ever.
fn left(ends: i64) -> i64 {
    if ends >= FOREVER { 0 } else { (ends - now()).max(1) }
}

fn ends(left: i64) -> i64 {
    if left < 0 { FOREVER } else { now() + left }
}

impl Redis {
    pub async fn connect(url: &str) -> Result<Self> {
        // A program with two libraries of encryption, or none chosen, would panic. One that was
        // chosen already stays.
        #[cfg(feature = "tls")]
        #[allow(deprecated)] // `ring` builds everywhere without other tools.
        let _ = rustls::crypto::ring::default_provider().install_default();
        let wait = Duration::from_secs(5);
        let patience = Patience { connect: wait, answer: wait, retries: 2 };
        Ok(Self {
            link: Link::open(url, patience).await.map_err(failed)?,
            write: Script::new(WRITE),
            get: Script::new(GET),
            hit: Script::new(HIT),
            own: Script::new(OWN),
        })
    }

    async fn call<T: FromRedisValue>(&self, call: &mut ScriptInvocation<'_>) -> Result<T> {
        call.invoke_async(&mut self.link.clone()).await.map_err(failed)
    }

    async fn write(&self, how: &str, record: &Record) -> Result<bool> {
        let left = left(record.ends);
        let mut call = self.write.key(key(&record.name));
        let call = call.arg(how).arg(&record.owner).arg(&record.data).arg(record.version);
        let done: bool = self.call(call.arg(left)).await?;
        // After the record: `list` forgets names that have none.
        if done && !record.owner.is_empty() {
            let mut own = self.own.key(owned(&record.owner));
            self.call::<()>(own.arg(&record.name).arg(left)).await?;
        }
        Ok(done)
    }

    async fn read(&self, how: &str, name: &str) -> Result<Option<Record>> {
        let mut call = self.get.key(key(name));
        let found: Option<(String, String, i64, i64)> = self.call(call.arg(how)).await?;
        let Some((owner, data, version, left)) = found else { return Ok(None) };
        if how == "take" && !owner.is_empty() {
            self.disown(&owner, &[name]).await?;
        }
        Ok(Some(Record { name: name.into(), owner, data, version, ends: ends(left) }))
    }

    async fn disown(&self, owner: &str, names: &[&str]) -> Result {
        self.link.clone().srem(owned(owner), names).await.map_err(failed)
    }
}

impl Backend for Redis {
    fn add<'a>(&'a self, record: &'a Record) -> Answer<'a, bool> {
        Box::pin(self.write("add", record))
    }

    fn put<'a>(&'a self, record: &'a Record) -> Answer<'a, ()> {
        Box::pin(async { self.write("put", record).await.map(drop) })
    }

    fn get<'a>(&'a self, name: &'a str) -> Answer<'a, Option<Record>> {
        Box::pin(self.read("get", name))
    }

    fn swap<'a>(&'a self, record: &'a Record) -> Answer<'a, bool> {
        Box::pin(self.write("swap", record))
    }

    fn take<'a>(&'a self, name: &'a str) -> Answer<'a, Option<Record>> {
        Box::pin(self.read("take", name))
    }

    fn list<'a>(&'a self, owner: &'a str) -> Answer<'a, Vec<Record>> {
        Box::pin(async move {
            let names: Vec<String> =
                self.link.clone().smembers(owned(owner)).await.map_err(failed)?;
            let found = try_join_all(names.iter().map(|name| self.read("get", name))).await?;
            let over = names.iter().zip(&found).filter(|(_, found)| found.is_none());
            let over: Vec<&str> = over.map(|(name, _)| name.as_str()).collect();
            if !over.is_empty() {
                self.disown(owner, &over).await?;
            }
            Ok(found.into_iter().flatten().collect())
        })
    }

    fn hit<'a>(&'a self, name: &'a str, until: i64) -> Answer<'a, (i64, i64)> {
        Box::pin(async move {
            let mut call = self.hit.key(key(name));
            let (count, left): (i64, i64) = self.call(call.arg(left(until))).await?;
            Ok((count, ends(left)))
        })
    }
}
