//! Looks things up.

mod cache;
mod lookups;
mod resolve;
mod servers;
mod system;
mod transport;

pub use servers::IntoServer;

use crate::{Kind, Record, Result, name};
use ax1s_core::IntoDuration;
use cache::Cache;
use std::{net::SocketAddr, sync::Arc, time::Duration};

/// How many answers are kept, unless you say otherwise.
const CACHED: usize = 1000;

/// Looks up names. Cheap to clone; clones share what they keep.
///
/// It asks the servers in order, and the next one when one fails. Answers are kept as long as they
/// say they may be.
///
/// **A name that does not exist, or has no such record, is an empty list and not an error.** Errors
/// are: `unavailable` when no server could answer, `timeout` when none answered in time, and
/// `invalid` when the name is not one.
///
/// ```no_run
/// # async fn example() -> ax1s_dns::Result {
/// use ax1s_dns::Dns;
/// let dns = Dns::new(["1.1.1.1", "8.8.8.8"]).timeout("1s").retries(1);
/// for server in dns.mx("example.com").await? {
///     println!("{} {}", server.priority, server.host);
/// }
/// # Ok(()) }
/// ```
#[derive(Debug, Clone)]
pub struct Dns {
    servers: Arc<[SocketAddr]>,
    timeout: Duration,
    retries: u32,
    cache: Option<Arc<Cache>>,
}

impl Dns {
    /// Asks these servers: `"1.1.1.1"`, `"1.1.1.1:5300"`, an `IpAddr` or a `SocketAddr`.
    ///
    /// They must look names up for others, as those of your provider do.
    ///
    /// # Panics
    /// When a text in the code is not an address. Text from elsewhere goes through
    /// `text.parse::<IpAddr>()?` first.
    pub fn new<S: IntoServer>(servers: impl IntoIterator<Item = S>) -> Self {
        Self {
            servers: servers.into_iter().map(IntoServer::into_server).collect(),
            timeout: Duration::from_secs(2),
            retries: 2,
            cache: Some(Arc::new(Cache::new(CACHED))),
        }
    }

    /// Asks the servers this computer uses, from `/etc/resolv.conf`.
    ///
    /// Its `timeout` and `attempts` options count too; `search` does not, so write full names.
    /// `/etc/hosts` is not read. Where there is no such file, as on Windows, this is an
    /// `unavailable` error: use [`Dns::new`] there.
    pub fn system() -> Result<Self> {
        system::read()
    }

    /// How long to wait for each server, each time. Two seconds, unless you say otherwise.
    pub fn timeout(mut self, timeout: impl IntoDuration) -> Self {
        self.timeout = timeout.into_duration();
        self
    }

    /// How many more times to go through all servers when none answered. Twice, unless you say
    /// otherwise.
    pub fn retries(mut self, retries: u32) -> Self {
        self.retries = retries;
        self
    }

    /// Keeps at most this many answers; 1000 unless you say otherwise. Starts empty.
    pub fn cache(mut self, answers: usize) -> Self {
        self.cache = (answers > 0).then(|| Arc::new(Cache::new(answers)));
        self
    }

    /// Asks every time.
    pub fn no_cache(self) -> Self {
        self.cache(0)
    }

    /// The servers it asks, in order.
    pub fn servers(&self) -> &[SocketAddr] {
        &self.servers
    }

    /// The records of one kind, whatever the kind. Other names for the name are followed, so the
    /// records may belong to another name than the one you asked for.
    ///
    /// ```no_run
    /// # async fn example(dns: ax1s_dns::Dns) -> ax1s_dns::Result {
    /// use ax1s_dns::Kind;
    /// for record in dns.lookup("example.com", Kind::from(65)).await? {
    ///     println!("{record}");
    /// }
    /// # Ok(()) }
    /// ```
    pub async fn lookup(&self, name: &str, kind: Kind) -> Result<Vec<Record>> {
        let (name, kind) = (name::clean(name)?, Kind::from(kind.number()));
        if let Some(cache) = &self.cache
            && let Some(records) = cache.get(&name, kind)
        {
            return Ok(records);
        }
        self.fresh(name, kind).await
    }

    /// Asks a server, and keeps the answer. The name must be clean.
    async fn fresh(&self, name: String, kind: Kind) -> Result<Vec<Record>> {
        let found = self.resolve(&name, kind).await?;
        if let Some(cache) = &self.cache {
            cache.put(name, kind, &found.records, found.keep);
        }
        Ok(found.records)
    }
}
