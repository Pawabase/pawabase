//! Counts in Redis, for several servers together.

use super::gcra::{Decision, Rate};
use redis::{
    Client, Script,
    aio::{ConnectionManager, ConnectionManagerConfig},
};
use sha2::{Digest, Sha256};
use std::{
    fmt::Write,
    sync::{
        OnceLock,
        atomic::{AtomicU64, Ordering::Relaxed},
    },
    time::{Duration, Instant},
};

/// The same as `Rate::ask`, in one step for all servers, and with the clock of Redis.
const ASK: &str = r"
local time = redis.call('TIME')
local now = time[1] * 1000000 + time[2]
local step, window = tonumber(ARGV[1]), tonumber(ARGV[2])
local owed = math.max((tonumber(redis.call('GET', KEYS[1])) or 0) - now, 0)
if owed + step > window then return {0, owed} end
owed = owed + step
redis.call('SET', KEYS[1], string.format('%.0f', now + owed), 'PX', math.ceil(owed / 1000))
return {1, owed}
";

/// A request does not wait longer than this for Redis.
const PATIENCE: Duration = Duration::from_millis(250);
/// After a failure, Redis is left alone for so many milliseconds.
const PAUSE: u64 = 1_000;

/// Where the counts are: an address such as `redis://127.0.0.1:6379`, a `redis::Client`, or a
/// `ConnectionManager` that you have already.
pub struct RedisServer(Source);

enum Source {
    Client(Box<Client>),
    Connection(ConnectionManager),
}

impl From<&str> for RedisServer {
    /// # Panics
    /// When this is not an address of Redis.
    #[track_caller]
    fn from(url: &str) -> Self {
        // A program with two libraries of encryption, or none chosen, would panic. One that was
        // chosen already stays.
        #[cfg(feature = "tls")]
        #[allow(deprecated)] // `ring` builds everywhere without other tools.
        let _ = rustls::crypto::ring::default_provider().install_default();
        match Client::open(url) {
            Ok(client) => client.into(),
            // The address may have a password in it, so it is not shown.
            Err(_) => panic!("This is not an address of Redis. Write it as \"redis://host:6379\"."),
        }
    }
}

impl From<String> for RedisServer {
    #[track_caller]
    fn from(url: String) -> Self {
        url.as_str().into()
    }
}

impl From<&String> for RedisServer {
    #[track_caller]
    fn from(url: &String) -> Self {
        url.as_str().into()
    }
}

impl From<Client> for RedisServer {
    fn from(client: Client) -> Self {
        Self(Source::Client(Box::new(client)))
    }
}

impl From<ConnectionManager> for RedisServer {
    fn from(connection: ConnectionManager) -> Self {
        Self(Source::Connection(connection))
    }
}

pub(super) struct Shared {
    source: Source,
    /// Made with the first request, because it needs a running Tokio.
    connection: OnceLock<ConnectionManager>,
    script: Script,
    start: Instant,
    /// Milliseconds after `start` until which Redis is left alone.
    paused: AtomicU64,
}

impl Shared {
    pub(super) fn new(server: RedisServer) -> Self {
        Self {
            source: server.0,
            connection: OnceLock::new(),
            script: Script::new(ASK),
            start: Instant::now(),
            paused: AtomicU64::new(0),
        }
    }

    /// `None` when Redis does not answer. Then nobody is stopped: a limit that is gone for a while
    /// is better than an app that is gone.
    pub(super) async fn ask(&self, name: &str, key: &str, rate: Rate) -> Option<Decision> {
        let now = self.start.elapsed().as_millis() as u64;
        if now < self.paused.load(Relaxed) {
            return None;
        }
        let problem = match tokio::time::timeout(PATIENCE, self.run(name, key, rate)).await {
            Ok(Ok((allowed, owed))) => return Some(rate.decision(allowed == 1, owed)),
            Ok(Err(error)) => error.to_string(),
            Err(_) => "it took too long".into(),
        };
        // Many requests can fail together. One of them tells about it.
        let now = self.start.elapsed().as_millis() as u64;
        if self.paused.swap(now + PAUSE, Relaxed) <= now {
            tracing::warn!(problem, "Redis does not answer, so requests are not limited");
        }
        None
    }

    async fn run(&self, name: &str, key: &str, rate: Rate) -> redis::RedisResult<(u8, u64)> {
        let mut connection = self.connection()?;
        let mut script = self.script.key(redis_key(name, key));
        script.arg(rate.step).arg(rate.window());
        script.invoke_async(&mut connection).await
    }

    fn connection(&self) -> redis::RedisResult<ConnectionManager> {
        if let Some(connection) = self.connection.get() {
            return Ok(connection.clone());
        }
        let connection = match &self.source {
            Source::Connection(connection) => connection.clone(),
            Source::Client(client) => {
                let config = ConnectionManagerConfig::new()
                    .set_number_of_retries(1)
                    .set_connection_timeout(Some(PATIENCE * 4))
                    .set_response_timeout(Some(PATIENCE * 4));
                ConnectionManager::new_lazy_with_config(*client.clone(), config)?
            }
        };
        Ok(self.connection.get_or_init(|| connection).clone())
    }
}

/// A hash, because the key can be a secret such as an API key, and can be long.
fn redis_key(name: &str, key: &str) -> String {
    let mut text = format!("ax1s:limit:{name}:");
    for byte in &Sha256::digest(key)[..16] {
        // Writing to a String cannot fail.
        let _ = write!(text, "{byte:02x}");
    }
    text
}
