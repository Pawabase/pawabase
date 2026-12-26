//! Agreeing with other servers on who runs what.
//!
//! Every run asks for two things at once: the time it stands for, which only one server ever
//! gets, and the job itself, which one server holds for as long as it runs it.

#[cfg(feature = "db")]
mod database;
mod memory;
#[cfg(feature = "redis")]
mod redis;

#[cfg(feature = "db")]
pub use database::Database;
pub use memory::Memory;
#[cfg(feature = "redis")]
pub use redis::Redis;

use ax1s_core::{Error, Id, Result};
use std::{convert::Infallible, future::Future, pin::Pin, sync::Arc, time::Duration};

/// How long to wait for the store before a run is left out.
const PATIENCE: Duration = Duration::from_secs(5);

/// How long it is remembered that a time was taken. Clocks may differ by almost this much.
const MEMORY: Duration = Duration::from_secs(600);

/// What a store gives back: a boxed future, so that `dyn Claims` works.
pub type Reply<'a, T> = Pin<Box<dyn Future<Output = Result<T>> + Send + 'a>>;

/// What a server asks for before it runs a job.
#[derive(Debug, Clone, PartialEq, Eq)]
#[non_exhaustive]
pub struct Claim {
    /// The name of the job.
    pub job: String,
    /// The planned time, in milliseconds since 1970. `None` for a run started by hand.
    pub time: Option<i64>,
    /// Who asks. Different for every run.
    pub owner: String,
    /// How long the job is held, unless it is extended.
    pub lease: Duration,
    /// How long to remember that the time was taken.
    pub remember: Duration,
}

impl Claim {
    /// A claim by an owner of its own. You need this only to try out a [`Claims`] of yours.
    pub fn new(job: impl Into<String>, time: Option<i64>, lease: Duration) -> Self {
        Self {
            job: job.into(),
            time,
            owner: Id::new().to_string(),
            lease,
            remember: MEMORY.saturating_add(lease),
        }
    }
}

/// The answer to a [`Claim`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Answer {
    /// Run it.
    Yours,
    /// Another server took this time.
    Taken,
    /// Another server still runs this job. The time was not taken.
    Busy,
}

/// A place that several servers can reach, where only one of them gets each run.
///
/// [`Memory`], `Redis` and `Database` are such places. For another one:
///
/// - `claim` has to be one step: of two servers that ask at the same moment, one gets
///   [`Answer::Yours`].
/// - Leases and remembered times end by themselves, by the clock of the store if it has one.
/// - An error means that the store cannot be reached. The run is then left out.
pub trait Claims: Send + Sync + 'static {
    /// Asks for a time, and for the job.
    fn claim<'a>(&'a self, claim: &'a Claim) -> Reply<'a, Answer>;

    /// Holds the job for another `lease` from now. `false` when another server has it.
    fn extend<'a>(&'a self, claim: &'a Claim) -> Reply<'a, bool>;

    /// Lets go of the job, if this owner still holds it. The time stays taken.
    fn release<'a>(&'a self, claim: &'a Claim) -> Reply<'a, ()>;
}

/// What [`once_across`](crate::Scheduler::once_across) takes: anything that is, or can become,
/// a [`Claims`].
pub trait IntoClaims {
    /// The store.
    fn into_claims(self) -> Arc<dyn Claims>;
}

impl<C: Claims> IntoClaims for C {
    fn into_claims(self) -> Arc<dyn Claims> {
        Arc::new(self)
    }
}

impl IntoClaims for Arc<dyn Claims> {
    fn into_claims(self) -> Arc<dyn Claims> {
        self
    }
}

pub(crate) struct Terms {
    pub(crate) lease: Duration,
    pub(crate) jitter: Duration,
}

/// A claim that was given to us.
pub(crate) struct Claimed {
    claims: Arc<dyn Claims>,
    claim: Claim,
}

impl Claimed {
    /// `None` when this server should not run it, for whatever reason.
    pub(crate) async fn take(
        claims: Arc<dyn Claims>,
        job: &str,
        time: Option<i64>,
        terms: Terms,
    ) -> Option<Self> {
        let mut claim = Claim::new(job, time, terms.lease);
        claim.remember = claim.remember.saturating_add(terms.jitter);
        let claimed = Self { claims, claim };
        match patient(claimed.claims.claim(&claimed.claim)).await {
            Ok(Answer::Yours) => Some(claimed),
            Ok(Answer::Taken) => {
                tracing::debug!(job, "another server took this run");
                None
            }
            Ok(Answer::Busy) => {
                tracing::warn!(
                    job,
                    "another server is still running it, so this run is left out"
                );
                None
            }
            Err(error) => {
                tracing::warn!(
                    job,
                    ?error,
                    "cannot ask the other servers, so this run is left out"
                );
                None
            }
        }
    }

    /// Keeps extending the lease, for as long as it is polled.
    pub(crate) async fn hold(&self) -> Infallible {
        let job = &self.claim.job;
        loop {
            tokio::time::sleep(self.claim.lease / 3).await;
            match patient(self.claims.extend(&self.claim)).await {
                Ok(true) => {}
                Ok(false) => tracing::warn!(job, "another server has taken this job over"),
                Err(error) => tracing::warn!(job, ?error, "the lease could not be extended"),
            }
        }
    }

    pub(crate) async fn release(self) {
        if let Err(error) = patient(self.claims.release(&self.claim)).await {
            tracing::warn!(
                job = self.claim.job,
                ?error,
                "the lease was not given back; it ends by itself"
            );
        }
    }
}

async fn patient<T>(reply: Reply<'_, T>) -> Result<T> {
    tokio::time::timeout(PATIENCE, reply)
        .await
        .unwrap_or_else(|_| {
            Err(Error::unavailable(
                "The store of the claims does not answer.",
            ))
        })
}
