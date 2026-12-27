//! The worker: which handlers it has, and how it goes about them.

mod held;
mod run;
mod settle;

use crate::{
    Error, Job, Queue, Result, Task,
    store::Taken,
    task::{Life, Shared},
};
use ax1s_core::{Backoff, IntoDuration};
use futures_util::future::BoxFuture;
use std::{
    any::TypeId,
    collections::{BTreeSet, HashMap},
    fmt,
    future::Future,
    sync::Arc,
    time::Duration,
};

type Run = Box<dyn Fn(Taken, Arc<Life>, Arc<Shared>) -> BoxFuture<'static, Result> + Send + Sync>;

/// Runs the jobs of a [`Queue`].
///
/// ```
/// # use ax1s_queue::{Backoff, Job, Queue, Result, Task, Worker};
/// # #[derive(serde::Serialize, serde::Deserialize, Job)]
/// # struct Resize { path: String }
/// # #[derive(serde::Serialize, serde::Deserialize, Job)]
/// # struct Mail { to: String }
/// # #[derive(Clone)] struct Mailer;
/// # impl Mailer { async fn send(&self, _: &str) -> Result { Ok(()) } }
/// async fn resize(job: Task<Resize>) -> Result {
///     println!("making {} smaller", job.path);
///     Ok(())
/// }
///
/// async fn mail(job: Task<Mail>) -> Result {
///     job.get::<Mailer>()?.send(&job.to).await
/// }
///
/// # #[tokio::main]
/// # async fn main() -> Result {
/// # let queue = Queue::memory();
/// let worker = Worker::new(queue)
///     .on(resize)
///     .on(mail)
///     .with(Mailer)
///     .concurrency(50)
///     .timeout("30s")
///     .backoff(Backoff::new("5s", "10m"));
/// worker.run_until(async { /* until this ends */ }).await
/// # }
/// ```
#[must_use = "a worker does nothing until you call `run`"]
pub struct Worker {
    queue: Queue,
    handlers: HashMap<&'static str, Run>,
    twice: Option<&'static str>,
    home: BTreeSet<&'static str>,
    queues: Option<Vec<String>>,
    shared: Shared,
    concurrency: usize,
    timeout: Duration,
    lease: Duration,
    grace: Duration,
    poll: Option<Duration>,
    backoff: Backoff,
}

impl fmt::Debug for Worker {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Worker")
            .field("jobs", &self.handlers.keys())
            .field("concurrency", &self.concurrency)
            .finish_non_exhaustive()
    }
}

impl Worker {
    /// A worker without handlers: add them with [`on`](Worker::on).
    pub fn new(queue: Queue) -> Self {
        Self {
            queue,
            handlers: HashMap::new(),
            twice: None,
            home: BTreeSet::new(),
            queues: None,
            shared: Shared::new(),
            concurrency: 10,
            timeout: Duration::from_secs(10 * 60),
            lease: Duration::from_secs(30),
            grace: Duration::from_secs(30),
            poll: None,
            backoff: Backoff::default(),
        }
    }

    /// Runs jobs of type `J` with this function or closure.
    ///
    /// An error, a panic or a timeout tries the job again later. See [`Task::give_up`] for errors
    /// where that is of no use. Jobs without a handler here are left for other workers.
    pub fn on<J, F, Fut>(mut self, handler: F) -> Self
    where
        J: Job,
        F: Fn(Task<J>) -> Fut + Send + Sync + 'static,
        Fut: Future<Output = Result> + Send + 'static,
    {
        let handler = Arc::new(handler);
        let run: Run = Box::new(move |taken, life, shared| {
            let handler = handler.clone();
            Box::pin(async move {
                let job = serde_json::from_str(&taken.payload).map_err(|error| {
                    life.give_up();
                    Error::invalid(format!("This is not a {}: {error}", J::NAME))
                })?;
                handler(Task::of(job, taken.claim.id, taken.attempt, life, shared)).await
            })
        });
        if self.handlers.insert(J::NAME, run).is_some() {
            self.twice = Some(J::NAME);
        }
        self.home.insert(J::QUEUE);
        self
    }

    /// Runs jobs of this name, in the queue named `default`, whatever they are: for programs that
    /// learn only while they run which jobs there are. The handler gets the payload as it was kept.
    pub fn on_name<F, Fut>(mut self, name: &'static str, handler: F) -> Self
    where
        F: Fn(Task<String>) -> Fut + Send + Sync + 'static,
        Fut: Future<Output = Result> + Send + 'static,
    {
        let run: Run = Box::new(move |taken, life, shared| {
            Box::pin(handler(Task::of(taken.payload, taken.claim.id, taken.attempt, life, shared)))
        });
        if self.handlers.insert(name, run).is_some() {
            self.twice = Some(name);
        }
        self.home.insert("default");
        self
    }

    /// Gives handlers something to use, such as a database. They reach it with [`Task::get`].
    pub fn with<T: Send + Sync + 'static>(mut self, thing: T) -> Self {
        self.shared.insert(TypeId::of::<T>(), Box::new(thing));
        self
    }

    /// How many jobs may run at the same time. 10 unless you say so.
    pub fn concurrency(mut self, jobs: usize) -> Self {
        self.concurrency = jobs.clamp(1, 100_000);
        self
    }

    /// How long one try may take, for jobs that do not say so themselves. Ten minutes unless you
    /// say so. A handler that never waits for anything cannot be stopped.
    pub fn timeout(mut self, limit: impl IntoDuration) -> Self {
        self.timeout = limit.into_duration();
        self
    }

    /// How long to wait after each failure. From a second up to an hour unless you say so.
    pub fn backoff(mut self, backoff: Backoff) -> Self {
        self.backoff = backoff;
        self
    }

    /// Looks in these queues, and empties the first before the next. Without this, it looks in the
    /// queues its jobs name themselves, in the order of the alphabet.
    pub fn queues<S: Into<String>>(mut self, queues: impl IntoIterator<Item = S>) -> Self {
        self.queues = Some(queues.into_iter().map(Into::into).collect());
        self
    }

    /// How long a job is held without a sign of life, before another worker may take it.
    /// 30 seconds unless you say so. A running job is held for longer again and again.
    pub fn lease(mut self, time: impl IntoDuration) -> Self {
        self.lease = time.into_duration().max(Duration::from_millis(50));
        self
    }

    /// How long running jobs may go on after the worker was told to stop. 30 seconds unless you
    /// say so. The rest is given back, and does not lose a try.
    pub fn grace(mut self, time: impl IntoDuration) -> Self {
        self.grace = time.into_duration();
        self
    }

    /// How often to look for jobs without being woken. The store knows a good time.
    pub fn poll(mut self, every: impl IntoDuration) -> Self {
        self.poll = Some(every.into_duration().max(Duration::from_millis(1)));
        self
    }

    /// Runs jobs until the program is told to stop, with Ctrl-C or SIGTERM. Then it takes no more,
    /// and waits for those that run.
    ///
    /// It goes on when the store cannot be reached, and tries again. An error means that it could
    /// not start.
    pub async fn run(self) -> Result {
        let stop = told_to_stop()?;
        self.run_until(stop).await
    }

    /// Runs jobs until this future ends.
    pub async fn run_until(self, stop: impl Future) -> Result {
        if let Some(name) = self.twice {
            return Err(Error::invalid(format!("The worker has two handlers for \"{name}\".")));
        }
        if self.handlers.is_empty() {
            return Err(Error::invalid("The worker has no handlers. Add them with .on(..)."));
        }
        if self.queues.as_ref().is_some_and(Vec::is_empty) {
            return Err(Error::invalid("The worker has no queues to look in."));
        }
        run::run(self, stop).await
    }
}

/// Ends when the program is told to stop. From this call on, Ctrl-C no longer ends it by itself.
#[cfg(unix)]
fn told_to_stop() -> Result<impl Future> {
    use tokio::signal::unix::{SignalKind, signal};
    let mut interrupt = signal(SignalKind::interrupt())?;
    let mut terminate = signal(SignalKind::terminate())?;
    Ok(async move {
        tokio::select! {
            _ = interrupt.recv() => {}
            _ = terminate.recv() => {}
        }
    })
}

/// Ends when the program is told to stop.
#[cfg(not(unix))]
fn told_to_stop() -> Result<impl Future> {
    Ok(async { tokio::signal::ctrl_c().await })
}
