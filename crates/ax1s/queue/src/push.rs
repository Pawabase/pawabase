//! Pushing jobs: how, and then `.await`.

use crate::{
    Error, Id, Job, Queue, Result,
    job::check,
    store::{NewJob, Pending, Pushed, When},
};
use ax1s_core::IntoDuration;
use std::{future::IntoFuture, time::SystemTime};

/// What `.urgent()` stands for.
const URGENT: i16 = 100;

/// One job on its way into the queue. See [`Queue::push`].
#[must_use = "the job is not in the queue until you `await` this"]
pub struct Push<'a> {
    queue: &'a Queue,
    job: Result<NewJob>,
    #[cfg(feature = "db")]
    tx: Option<ax1s_db::Tx>,
}

/// Many jobs on their way into the queue. See [`Queue::push_many`].
#[must_use = "the jobs are not in the queue until you `await` this"]
pub struct PushMany<'a> {
    queue: &'a Queue,
    jobs: Result<Vec<NewJob>>,
    #[cfg(feature = "db")]
    tx: Option<ax1s_db::Tx>,
}

fn new<J: Job>(job: &J) -> Result<NewJob> {
    check("the name of a job", J::NAME, 100)?;
    check("the name of a queue", J::QUEUE, 100)?;
    let payload = serde_json::to_string(job).map_err(|error| {
        Error::invalid(format!("This {} cannot be written as JSON: {error}", J::NAME))
    })?;
    Ok(NewJob {
        id: Id::new(),
        name: J::NAME.into(),
        queue: J::QUEUE.into(),
        payload,
        priority: 0,
        tries: u32::from(J::RETRIES) + 1,
        timeout: J::TIMEOUT,
        unique: None,
        when: When::Now,
    })
}

/// The options both have. `change` runs for each job.
macro_rules! options {
    () => {
        /// Starts it after this long.
        pub fn delay(self, wait: impl IntoDuration) -> Self {
            let wait = wait.into_duration();
            self.change(|job| job.when = When::In(wait))
        }

        /// Starts it at this time: a `SystemTime`, or a `DateTime` of chrono.
        pub fn at(self, time: impl Into<SystemTime>) -> Self {
            let time = time.into();
            self.change(|job| job.when = When::At(time))
        }

        /// Tries it again this often after it failed the first time.
        pub fn retries(self, retries: u16) -> Self {
            self.change(|job| job.tries = u32::from(retries) + 1)
        }

        /// Stops a try that takes longer than this.
        pub fn timeout(self, limit: impl IntoDuration) -> Self {
            let limit = limit.into_duration();
            self.change(|job| job.timeout = Some(limit))
        }

        /// Goes before jobs with a lower number. Without this it is 0.
        pub fn priority(self, priority: i16) -> Self {
            self.change(|job| job.priority = priority)
        }

        /// Goes before everything else: priority 100.
        pub fn urgent(self) -> Self {
            self.priority(URGENT)
        }

        /// Puts it in this queue instead of the job's own. A worker must look there: see
        /// [`Worker::queues`](crate::Worker::queues).
        pub fn on(mut self, queue: impl Into<String>) -> Self {
            let queue = queue.into();
            if let Err(error) = check("the name of a queue", &queue, 100) {
                self.fail(error);
            }
            self.change(|job| job.queue = queue.clone().into())
        }

        /// Pushes within your transaction: the job is there only if you commit.
        ///
        /// Then workers of this program are woken; others find it the next time they look.
        #[cfg(feature = "db")]
        pub fn within(mut self, tx: &ax1s_db::Tx) -> Self {
            self.tx = Some(tx.clone());
            self
        }
    };
}

impl<'a> Push<'a> {
    pub(crate) fn new<J: Job>(queue: &'a Queue, job: &J) -> Self {
        Self {
            queue,
            job: new(job),
            #[cfg(feature = "db")]
            tx: None,
        }
    }

    options!();

    /// Keeps only one job of this type with this key, until it is done or has failed for good.
    /// The push of a second one succeeds, and returns the first with `duplicate` set.
    pub fn unique(mut self, key: impl AsRef<str>) -> Self {
        let key = key.as_ref();
        if let Err(error) = check("a unique key", key, 255) {
            self.fail(error);
        }
        self.change(|job| job.unique = Some(format!("{}\n{key}", job.name)))
    }

    fn change(mut self, change: impl Fn(&mut NewJob)) -> Self {
        if let Ok(job) = &mut self.job {
            change(job);
        }
        self
    }

    fn fail(&mut self, error: Error) {
        self.job = Err(error);
    }
}

impl<'a> PushMany<'a> {
    pub(crate) fn new<J: Job>(queue: &'a Queue, jobs: impl IntoIterator<Item = J>) -> Self {
        Self {
            queue,
            jobs: jobs.into_iter().map(|job| new(&job)).collect(),
            #[cfg(feature = "db")]
            tx: None,
        }
    }

    options!();

    fn change(mut self, change: impl Fn(&mut NewJob)) -> Self {
        if let Ok(jobs) = &mut self.jobs {
            jobs.iter_mut().for_each(change);
        }
        self
    }

    fn fail(&mut self, error: Error) {
        self.jobs = Err(error);
    }
}

impl<'a> IntoFuture for Push<'a> {
    type Output = Result<Pushed>;
    type IntoFuture = Pending<'a, Pushed>;

    fn into_future(self) -> Self::IntoFuture {
        Box::pin(async move {
            let jobs = vec![self.job?];
            #[cfg(feature = "db")]
            let pushed = match &self.tx {
                Some(tx) => self.queue.store.push_within(tx, jobs).await?,
                None => self.queue.store.push(jobs).await?,
            };
            #[cfg(not(feature = "db"))]
            let pushed = self.queue.store.push(jobs).await?;
            pushed.first().copied().ok_or_else(|| Error::internal("The store kept no job."))
        })
    }
}

impl<'a> IntoFuture for PushMany<'a> {
    type Output = Result<Vec<Id>>;
    type IntoFuture = Pending<'a, Vec<Id>>;

    fn into_future(self) -> Self::IntoFuture {
        Box::pin(async move {
            let jobs = self.jobs?;
            if jobs.is_empty() {
                return Ok(Vec::new());
            }
            #[cfg(feature = "db")]
            let pushed = match &self.tx {
                Some(tx) => self.queue.store.push_within(tx, jobs).await?,
                None => self.queue.store.push(jobs).await?,
            };
            #[cfg(not(feature = "db"))]
            let pushed = self.queue.store.push(jobs).await?;
            Ok(pushed.into_iter().map(|job| job.id).collect())
        })
    }
}
