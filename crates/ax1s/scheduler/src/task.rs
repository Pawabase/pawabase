//! What a job does: any `async fn() -> Result`, with or without a [`Run`].

use crate::DateTime;
use ax1s_core::Result;
use std::{future::Future, pin::Pin};

/// Which run this is. Take it as the only argument of a job to know the time it stands for.
///
/// ```
/// use ax1s_core::Result;
/// use ax1s_scheduler::{Run, Scheduler};
///
/// async fn report(run: Run) -> Result {
///     println!("{} for {}", run.name, run.planned.format("%d %B"));
///     Ok(())
/// }
///
/// let scheduler = Scheduler::new().daily("00:05", "report", report);
/// ```
#[derive(Debug, Clone, PartialEq, Eq)]
#[non_exhaustive]
pub struct Run {
    /// The name of the job.
    pub name: String,
    /// The time it was planned for, which is a little before the time it really started.
    pub planned: DateTime,
    /// Whether it was started with [`Handle::trigger`](crate::Handle::trigger).
    pub triggered: bool,
}

/// Something a job can do. Every `Fn() -> impl Future<Output = Result>` is one, and every
/// `Fn(Run) -> impl Future<Output = Result>`.
///
/// `Args` is only there to tell those two apart: you never write it.
pub trait Task<Args>: Send + Sync + 'static {
    /// Starts it.
    fn start(&self, run: Run) -> Pin<Box<dyn Future<Output = Result> + Send>>;
}

impl<F, Work> Task<()> for F
where
    F: Fn() -> Work + Send + Sync + 'static,
    Work: Future<Output = Result> + Send + 'static,
{
    fn start(&self, _: Run) -> Pin<Box<dyn Future<Output = Result> + Send>> {
        Box::pin(self())
    }
}

impl<F, Work> Task<Run> for F
where
    F: Fn(Run) -> Work + Send + Sync + 'static,
    Work: Future<Output = Result> + Send + 'static,
{
    fn start(&self, run: Run) -> Pin<Box<dyn Future<Output = Result> + Send>> {
        Box::pin(self(run))
    }
}
