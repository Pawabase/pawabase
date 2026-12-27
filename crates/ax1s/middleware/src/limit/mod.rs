//! Not more than so many requests in so much time.

mod gcra;
mod headers;
mod memory;
#[cfg(feature = "redis")]
mod redis;

#[cfg(feature = "redis")]
pub use redis::RedisServer;

use crate::client_ip;
use ax1s_core::IntoDuration;
use ax1s_http::{Middleware, Next, Request, Response};
use gcra::{Decision, Rate};
use memory::Memory;
use std::{borrow::Cow, fmt::Display, net::IpAddr, time::Duration};

/// Limits how often someone may ask, and answers with 429 when it is too often.
///
/// Callers are told apart by their address, or by anything you like:
///
/// ```
/// use ax1s_http::RequestExt;
/// use ax1s_middleware::Limit;
///
/// Limit::per_minute(100);
/// Limit::new(5, "15m");                                      // five in fifteen minutes
/// Limit::per_minute(10).by(|req| req.header("x-api-key"));   // for each key
/// Limit::per_minute(100).behind(1);                          // one proxy in front of the app
/// ```
///
/// All of them can come at once, and then one more each time a share of the window has passed: with
/// `per_minute(60)` that is one each second. So in the first minute there can be almost twice as
/// many, and never more than the limit at one moment.
///
/// Every answer says how things stand: `RateLimit-Limit`, `RateLimit-Remaining` and
/// `RateLimit-Reset` (seconds until all are allowed again), and `Retry-After` with a 429.
///
/// The counts are in this process. With several servers, each has its own, unless they share them
/// in Redis (`redis`, with the feature of that name).
pub struct Limit {
    rate: Rate,
    key: Key,
    proxies: usize,
    memory: Memory,
    #[cfg(feature = "redis")]
    name: String,
    #[cfg(feature = "redis")]
    shared: Option<redis::Shared>,
}

type Key = Box<dyn for<'a> Fn(&'a Request) -> Option<Cow<'a, str>> + Send + Sync>;

/// Remembered unless [`Limit::max_keys`] says otherwise.
const MAX_KEYS: usize = 100_000;

impl Limit {
    /// So many in this time.
    ///
    /// # Panics
    /// With zero, or with more than a million in a second.
    #[track_caller]
    pub fn new(count: u32, window: impl IntoDuration) -> Self {
        let window = window.into_duration();
        Self {
            rate: Rate::new(count, window),
            key: Box::new(|_| None),
            proxies: 0,
            memory: Memory::new(MAX_KEYS),
            #[cfg(feature = "redis")]
            name: format!("{count}:{}", window.as_millis()),
            #[cfg(feature = "redis")]
            shared: None,
        }
    }

    /// So many in a second.
    #[track_caller]
    pub fn per_second(count: u32) -> Self {
        Self::new(count, Duration::from_secs(1))
    }

    /// So many in a minute.
    #[track_caller]
    pub fn per_minute(count: u32) -> Self {
        Self::new(count, Duration::from_secs(60))
    }

    /// So many in an hour.
    #[track_caller]
    pub fn per_hour(count: u32) -> Self {
        Self::new(count, Duration::from_secs(3600))
    }

    /// Tells callers apart by a text of the request. Without one, by their address.
    ///
    /// Do not trust what callers can make up: with a new key each time, nobody is ever stopped.
    /// Put the limit behind what checks the key.
    pub fn by(
        mut self,
        key: impl for<'a> Fn(&'a Request) -> Option<&'a str> + Send + Sync + 'static,
    ) -> Self {
        self.key = Box::new(move |req| key(req).map(Cow::Borrowed));
        self
    }

    /// Like [`by`](Limit::by), for a key that is made here: a number, an id, several things put
    /// together.
    ///
    /// ```
    /// # use ax1s_middleware::Limit;
    /// #[derive(Clone)]
    /// struct User { id: u64 }
    ///
    /// Limit::per_minute(60).by_owned(|req| Some(req.extensions().get::<User>()?.id));
    /// ```
    pub fn by_owned<K: Display>(
        mut self,
        key: impl Fn(&Request) -> Option<K> + Send + Sync + 'static,
    ) -> Self {
        self.key = Box::new(move |req| key(req).map(|key| key.to_string().into()));
        self
    }

    /// How many proxies of yours stand in front of this app, such as a load balancer. The address is
    /// then taken from `X-Forwarded-For`. See [`client_ip`].
    pub fn behind(mut self, proxies: usize) -> Self {
        self.proxies = proxies;
        self
    }

    /// How many callers are remembered, about 100 000 unless you say so. When there are more, those
    /// who asked the least are forgotten first. One takes about 50 bytes.
    pub fn max_keys(mut self, most: usize) -> Self {
        self.memory = Memory::new(most);
        self
    }

    /// Counts in Redis, so that all your servers share one limit.
    ///
    /// Takes an address, a `redis::Client` or a `ConnectionManager`. When Redis does not answer
    /// within a quarter of a second, requests are let through, and a warning is logged.
    ///
    /// ```no_run
    /// # use ax1s_middleware::Limit;
    /// Limit::per_minute(100).redis("redis://127.0.0.1:6379").name("api");
    /// ```
    ///
    /// # Panics
    /// When this is not an address of Redis.
    #[cfg(feature = "redis")]
    #[track_caller]
    pub fn redis(mut self, server: impl Into<RedisServer>) -> Self {
        self.shared = Some(redis::Shared::new(server.into()));
        self
    }

    /// Limits with the same name share their counts in Redis. Without a name, those with the same
    /// numbers do.
    #[cfg(feature = "redis")]
    pub fn name(mut self, name: impl Into<String>) -> Self {
        self.name = name.into();
        self
    }

    /// The address is written differently from any other key, so that a header cannot stand for it.
    fn key<'a>(&self, req: &'a Request) -> Cow<'a, str> {
        match (self.key)(req) {
            Some(key) => match key.starts_with('@') {
                true => format!("@@{key}").into(),
                false => key,
            },
            None => match client_ip(req, self.proxies) {
                Some(ip) => format!("@{}", network(ip)).into(),
                None => "@".into(),
            },
        }
    }

    #[cfg(feature = "redis")]
    async fn ask(&self, key: &str) -> Option<Decision> {
        match &self.shared {
            Some(shared) => shared.ask(&self.name, key, self.rate).await,
            None => Some(self.memory.ask(key, self.rate)),
        }
    }

    #[cfg(not(feature = "redis"))]
    async fn ask(&self, key: &str) -> Option<Decision> {
        Some(self.memory.ask(key, self.rate))
    }
}

/// One home has a whole /64 of IPv6 addresses, so all of those count as one.
fn network(ip: IpAddr) -> IpAddr {
    match ip {
        IpAddr::V4(_) => ip,
        IpAddr::V6(ip) => IpAddr::V6((ip.to_bits() >> 64 << 64).into()),
    }
}

impl Middleware for Limit {
    async fn call(&self, req: Request, next: Next) -> Response {
        let key = self.key(&req).into_owned();
        let Some(decision) = self.ask(&key).await else {
            return next.run(req).await;
        };
        let mut response = match decision.allowed {
            true => next.run(req).await,
            false => headers::refuse(&decision),
        };
        headers::write(response.headers_mut(), self.rate, &decision);
        response
    }
}
