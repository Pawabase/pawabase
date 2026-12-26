//! Answers questions about your own names.

mod answer;
mod listen;
mod respond;

pub use answer::{Answer, IntoAnswer, Question};
pub use listen::{Bound, Stop};

use crate::{Result, Zone};
use ax1s_core::IntoDuration;
use respond::{Handler, Shared};
use std::{sync::Arc, time::Duration};
use tokio::net::ToSocketAddrs;

/// A DNS server for your own zones, over UDP and TCP.
///
/// It only answers for what you give it. Everything else is refused, so it can never be used to
/// look up the names of others.
///
/// ```no_run
/// # async fn example() -> ax1s_dns::Result {
/// use ax1s_dns::{Server, Zone};
///
/// let zone = Zone::new("example.com").a("@", [203, 0, 113, 10]);
/// Server::new().zone(zone).listen("0.0.0.0:53").await?;
/// # Ok(()) }
/// ```
#[must_use = "a server does nothing until it listens"]
pub struct Server {
    zones: Vec<Zone>,
    handler: Option<Handler>,
    limits: Limits,
}

/// What strangers may use of us.
#[derive(Debug, Clone, Copy)]
struct Limits {
    connections: usize,
    idle: Duration,
    answer_within: Duration,
}

impl Default for Server {
    fn default() -> Self {
        let limits = Limits {
            connections: 256,
            idle: Duration::from_secs(10),
            answer_within: Duration::from_secs(4),
        };
        Self {
            zones: Vec::new(),
            handler: None,
            limits,
        }
    }
}

impl Server {
    /// A server that refuses everything, until you add to it.
    pub fn new() -> Self {
        Self::default()
    }

    /// Answers for this zone. With several, the one closest to the name counts.
    pub fn zone(mut self, zone: Zone) -> Self {
        self.zones.push(zone);
        self
    }

    /// Answers names outside of the zones with a function, for example from a database.
    ///
    /// It may give a list of records, an `Option`, a `Result` or an [`Answer`]; see [`IntoAnswer`].
    ///
    /// ```no_run
    /// # async fn find_records(name: &str, kind: ax1s_dns::Kind) -> ax1s_dns::Result<Vec<ax1s_dns::Record>> { Ok(vec![]) }
    /// # async fn example() -> ax1s_dns::Result {
    /// use ax1s_dns::{Question, Server};
    ///
    /// Server::new()
    ///     .answer(async |ask: Question| find_records(&ask.name, ask.kind).await)
    ///     .listen("0.0.0.0:53")
    ///     .await?;
    /// # Ok(()) }
    /// ```
    ///
    /// When it needs something of its own, such as a database, clone that for each question:
    ///
    /// ```no_run
    /// # #[derive(Clone)] struct Db;
    /// # impl Db { async fn find(&self, name: &str) -> ax1s_dns::Result<Vec<ax1s_dns::Record>> { Ok(vec![]) } }
    /// # let db = Db;
    /// # use ax1s_dns::{Question, Server};
    /// let server = Server::new().answer(move |ask: Question| {
    ///     let db = db.clone();
    ///     async move { db.find(&ask.name).await }
    /// });
    /// ```
    ///
    /// Refuse the names that are not yours with [`Answer::refused`].
    pub fn answer<F, Fut>(mut self, answer: F) -> Self
    where
        F: Fn(Question) -> Fut + Send + Sync + 'static,
        Fut: Future<Output: IntoAnswer> + Send + 'static,
    {
        self.handler = Some(Arc::new(move |question| {
            let answer = answer(question);
            Box::pin(async move { answer.await.into_answer() })
        }));
        self
    }

    /// How many TCP connections may be open at once. 256, unless you say otherwise; at least one.
    pub fn connections(mut self, most: usize) -> Self {
        self.limits.connections = most.clamp(1, tokio::sync::Semaphore::MAX_PERMITS);
        self
    }

    /// How long a TCP connection may take to send its next question, or to take an answer. Ten
    /// seconds, unless you say otherwise.
    pub fn idle(mut self, idle: impl IntoDuration) -> Self {
        self.limits.idle = idle.into_duration();
        self
    }

    /// How long the function of [`Server::answer`] may take. Four seconds, unless you say otherwise:
    /// most who ask have given up by then.
    pub fn answer_within(mut self, time: impl IntoDuration) -> Self {
        self.limits.answer_within = time.into_duration();
        self
    }

    /// Takes the address, for UDP and TCP, and does not answer yet. With port 0 the system picks a
    /// free one; [`Bound::addr`] tells which.
    ///
    /// ```
    /// # #[tokio::main(flavor = "current_thread")] async fn main() -> ax1s_dns::Result {
    /// use ax1s_dns::{Dns, Server, Zone};
    ///
    /// let server = Server::new().zone(Zone::new("test").a("@", [127, 0, 0, 1]));
    /// let bound = server.bind("127.0.0.1:0").await?;
    /// let (addr, stop) = (bound.addr(), bound.stopper());
    /// let running = tokio::spawn(bound.run());
    ///
    /// assert_eq!(Dns::new([addr]).ip("test").await?.len(), 1);
    ///
    /// stop.stop();
    /// running.await??;
    /// # Ok(()) }
    /// ```
    ///
    /// A mistake in a zone is an `invalid` error here.
    pub async fn bind(self, addr: impl ToSocketAddrs) -> Result<Bound> {
        let shared = Shared::new(self.zones, self.handler, self.limits)?;
        Bound::new(addr, shared).await
    }

    /// Takes the address and answers until the program ends.
    ///
    /// Ports below 1024, such as 53, often need more rights than a normal user has.
    pub async fn listen(self, addr: impl ToSocketAddrs) -> Result {
        self.bind(addr).await?.run().await
    }
}
