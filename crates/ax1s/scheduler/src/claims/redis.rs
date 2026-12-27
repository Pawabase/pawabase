//! Claims in Redis.

use super::{Answer, Claim, Claims, Reply};
use ::redis::{
    Client, Script,
    aio::{ConnectionManager, ConnectionManagerConfig},
};
use ax1s_core::{OrError, Result};
use std::time::Duration;

/// Takes the time and the job in one step. Keys: the lease, and the time if there is one.
const CLAIM: &str = r"
if KEYS[2] and redis.call('exists', KEYS[2]) == 1 then return 1 end
if not redis.call('set', KEYS[1], ARGV[1], 'NX', 'PX', ARGV[2]) then return 2 end
if KEYS[2] then redis.call('set', KEYS[2], ARGV[1], 'PX', ARGV[3]) end
return 0";

/// A lease that ran out, and that nobody took, is taken again.
const EXTEND: &str = r"
local owner = redis.call('get', KEYS[1])
if owner and owner ~= ARGV[1] then return 0 end
redis.call('set', KEYS[1], ARGV[1], 'PX', ARGV[2])
return 1";

const RELEASE: &str = r"
if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end
return 0";

/// Claims in Redis. Old ones go away by themselves.
///
/// ```no_run
/// use ax1s_core::Result;
/// use ax1s_scheduler::{Redis, Scheduler};
///
/// # async fn beat() -> Result { Ok(()) }
/// # async fn start() -> Result {
/// Scheduler::new()
///     .once_across(Redis::connect("redis://127.0.0.1").await?)
///     .every("30s", "heartbeat", beat)
///     .run()
///     .await
/// # }
/// ```
#[derive(Clone)]
pub struct Redis {
    connection: ConnectionManager,
    prefix: String,
    scripts: std::sync::Arc<[Script; 3]>,
}

impl Redis {
    /// Connects, and connects again by itself when the connection is lost.
    pub async fn connect(url: &str) -> Result<Self> {
        // A program with two libraries of encryption, or none chosen, would panic. One that was
        // chosen already stays.
        #[cfg(feature = "tls")]
        #[allow(deprecated)] // `ring` builds everywhere without other tools.
        let _ = rustls::crypto::ring::default_provider().install_default();
        let client = Client::open(url).or_invalid("This is not the address of a Redis.")?;
        let config = ConnectionManagerConfig::new()
            .set_number_of_retries(2)
            .set_max_delay(Duration::from_secs(1))
            .set_connection_timeout(Some(Duration::from_secs(3)))
            .set_response_timeout(Some(Duration::from_secs(3)));
        let connection = ConnectionManager::new_with_config(client, config)
            .await
            .or_unavailable("Redis cannot be reached.")?;
        Ok(Self::new(connection))
    }

    /// Uses a connection that you have already.
    pub fn new(connection: ConnectionManager) -> Self {
        let scripts = [CLAIM, EXTEND, RELEASE].map(Script::new).into();
        Self { connection, prefix: "ax1s:scheduler".into(), scripts }
    }

    /// What every key begins with, instead of `ax1s:scheduler`. Programs that share a Redis, and
    /// have jobs with the same names, need one of their own.
    pub fn prefix(mut self, prefix: impl Into<String>) -> Self {
        self.prefix = prefix.into();
        self
    }

    /// The braces keep all keys of a job on one node of a cluster.
    fn lease_key(&self, claim: &Claim) -> String {
        format!("{}:{{{}}}:lease", self.prefix, claim.job)
    }
}

/// Redis takes no time of zero.
fn millis(duration: Duration) -> u64 {
    u64::try_from(duration.as_millis()).unwrap_or(u64::MAX).max(1)
}

impl Claims for Redis {
    fn claim<'a>(&'a self, claim: &'a Claim) -> Reply<'a, Answer> {
        Box::pin(async {
            let mut call = self.scripts[0].key(self.lease_key(claim));
            if let Some(time) = claim.time {
                call.key(format!("{}:{{{}}}:{time}", self.prefix, claim.job));
            }
            call.arg(&claim.owner).arg(millis(claim.lease)).arg(millis(claim.remember));
            let answer: u8 = call.invoke_async(&mut self.connection.clone()).await?;
            Ok(match answer {
                0 => Answer::Yours,
                1 => Answer::Taken,
                _ => Answer::Busy,
            })
        })
    }

    fn extend<'a>(&'a self, claim: &'a Claim) -> Reply<'a, bool> {
        Box::pin(async {
            let mut call = self.scripts[1].key(self.lease_key(claim));
            call.arg(&claim.owner).arg(millis(claim.lease));
            Ok(call.invoke_async(&mut self.connection.clone()).await?)
        })
    }

    fn release<'a>(&'a self, claim: &'a Claim) -> Reply<'a, ()> {
        Box::pin(async {
            let mut call = self.scripts[2].key(self.lease_key(claim));
            let _: u8 = call.arg(&claim.owner).invoke_async(&mut self.connection.clone()).await?;
            Ok(())
        })
    }
}
