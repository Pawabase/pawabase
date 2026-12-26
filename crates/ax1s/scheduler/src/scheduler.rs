//! Saying what runs when, and starting it.

use crate::{
    Claims, Handle, IntoClaims,
    engine::{self, Shared},
    job::Job,
    schedule::{Interval, Schedule, length},
    task::Task,
};
use ax1s_core::{Error, OrError, Result};
use chrono::Utc;
use chrono_tz::Tz;
use std::{collections::HashSet, future::Future, sync::Arc, time::Duration};

/// The longest name, in bytes, so that it fits in the key of every store.
const LONGEST_NAME: usize = 200;

/// A lease shorter than this would run out before it could be extended.
const SHORTEST_LEASE: Duration = Duration::from_millis(100);

/// The jobs of your program, and when they run.
///
/// ```no_run
/// use ax1s_core::Result;
/// use ax1s_scheduler::Scheduler;
///
/// # async fn clean_up() -> Result { Ok(()) }
/// # async fn start() -> Result {
/// let scheduler = Scheduler::new()
///     .zone("Africa/Lagos")
///     .daily("03:00", "clean up", clean_up)
///     .timeout("10m")
///     .start()?;
///
/// scheduler.trigger("clean up");
/// scheduler.stop().await;
/// # Ok(())
/// # }
/// ```
#[must_use = "nothing runs before `run` or `start`"]
pub struct Scheduler {
    zone: Tz,
    jobs: Vec<Job>,
    claims: Option<Arc<dyn Claims>>,
    lease: Duration,
    grace: Option<Duration>,
    problems: Vec<Error>,
}

impl Default for Scheduler {
    fn default() -> Self {
        Self::new()
    }
}

impl Scheduler {
    /// A scheduler with no jobs yet, in UTC.
    pub fn new() -> Self {
        Self {
            zone: Tz::UTC,
            jobs: Vec::new(),
            claims: None,
            lease: Duration::from_secs(30),
            grace: None,
            problems: Vec::new(),
        }
    }

    /// The time zone of every cron expression and time of day, such as `"Africa/Lagos"`.
    pub fn zone(mut self, name: &str) -> Self {
        match name.parse() {
            Ok(zone) => self.zone = zone,
            Err(_) => self.problems.push(Error::invalid(format!(
                "{name:?} is not a time zone. Write it as \"Africa/Lagos\"."
            ))),
        }
        self
    }

    /// Runs a job again and again, this long after each other. The first time is one interval
    /// after the start.
    ///
    /// With [`once_across`](Self::once_across), the times are counted from 1 January 1970 in UTC
    /// instead, so that all servers have the same ones: `"10m"` is then at :00, :10, :20 and so on.
    pub fn every<Args>(
        self,
        interval: impl Interval,
        name: impl Into<String>,
        task: impl Task<Args>,
    ) -> Self {
        self.add(Schedule::every(interval), name, task)
    }

    /// Runs a job by a cron expression: minute, hour, day of the month, month and day of the week,
    /// with seconds in front if you want them.
    ///
    /// When the clocks change, a time that does not exist runs right after the gap, and a time
    /// that comes twice runs once. Expressions with a `*` or a step in the time, such as
    /// `*/30 * * * *`, go by what the clock shows: nothing in the gap, and both of the doubled
    /// hours.
    pub fn cron<Args>(
        self,
        expression: &str,
        name: impl Into<String>,
        task: impl Task<Args>,
    ) -> Self {
        self.add(Schedule::cron(expression), name, task)
    }

    /// Runs a job every day at this time, such as `"09:00"`.
    pub fn daily<Args>(self, time: &str, name: impl Into<String>, task: impl Task<Args>) -> Self {
        self.add(Schedule::daily(time), name, task)
    }

    /// Runs a job one time, this long after the start.
    ///
    /// It belongs to this server: with [`once_across`](Self::once_across), every server still runs
    /// its own.
    pub fn once<Args>(
        self,
        after: impl Interval,
        name: impl Into<String>,
        task: impl Task<Args>,
    ) -> Self {
        self.add(Schedule::once(after), name, task)
    }

    /// Stops a run of the job before this one after this long. It then counts as failed.
    pub fn timeout(self, most: impl Interval) -> Self {
        self.change("timeout", length(most), |job, most| {
            job.timeout = Some(most)
        })
    }

    /// Starts each run of the job before this one a little later, by chance, up to this long.
    /// Things that would otherwise all ask the same service at nine sharp then do not.
    pub fn jitter(self, most: impl Interval) -> Self {
        self.change("jitter", length(most), |job, most| job.jitter = most)
    }

    /// With several servers, lets only one of them run each time, and never two at once.
    ///
    /// Give every server the same store: a database, Redis, or your own [`Claims`].
    pub fn once_across(mut self, claims: impl IntoClaims) -> Self {
        self.claims = Some(claims.into_claims());
        self
    }

    /// How long after a server died another may run its job: 30 seconds. A server that lives
    /// extends its claim all the time, so a job may take much longer than this.
    pub fn lease(mut self, length: impl Interval) -> Self {
        match length.read() {
            Ok(lease) if lease >= SHORTEST_LEASE => self.lease = lease,
            Ok(_) => self
                .problems
                .push(Error::invalid("A lease has to be 100ms or longer.")),
            Err(error) => self.problems.push(error),
        }
        self
    }

    /// How long stopping waits for what still runs. After that it is cut off. Without this,
    /// stopping waits as long as it takes.
    pub fn grace(mut self, most: impl Interval) -> Self {
        match most.read() {
            Ok(grace) => self.grace = Some(grace),
            Err(error) => self.problems.push(error),
        }
        self
    }

    /// Runs until the program is told to stop, by Ctrl-C or SIGTERM. What runs then may finish,
    /// unless Ctrl-C or SIGTERM comes again.
    pub async fn run(self) -> Result {
        let mut signals = engine::Signals::new()?;
        let handle = self.start()?;
        signals.wait().await;
        tracing::info!("stopping the scheduler");
        tokio::select! {
            () = handle.stop() => {}
            () = signals.wait() => handle.stop_now().await,
        }
        Ok(())
    }

    /// Runs until this future is done, and lets what runs then finish.
    pub async fn run_until(self, end: impl Future<Output = ()>) -> Result {
        let handle = self.start()?;
        end.await;
        handle.stop().await;
        Ok(())
    }

    /// Starts in the background. Every mistake made on the way here is an error now.
    pub fn start(mut self) -> Result<Handle> {
        let runtime = tokio::runtime::Handle::try_current().or_error(
            ax1s_core::Kind::Internal,
            "The scheduler needs to run inside Tokio.",
        )?;
        let now = Utc::now().with_timezone(&self.zone);
        let mut names = HashSet::new();
        for job in &mut self.jobs {
            job.schedule.begin(now, self.claims.is_some());
            let slot = &mut *job.slot.lock();
            job.plan(slot, now);
            let problem = if !names.insert(&job.name) {
                "There are two jobs with this name."
            } else if job.name.is_empty() || job.name.trim() != job.name {
                "A name cannot be empty, or begin or end with a space."
            } else if job.name.len() > LONGEST_NAME {
                "This name is too long. Use 200 bytes at most."
            } else if slot.next.is_none() {
                "Its time never comes."
            } else {
                continue;
            };
            self.problems.push(about(&job.name, problem));
        }
        if let Some(problem) = all(self.problems) {
            return Err(problem);
        }
        let shared = Shared::new(
            self.zone,
            self.jobs,
            self.claims,
            self.lease,
            self.grace,
            runtime,
        );
        Ok(Handle::start(shared))
    }

    fn add<Args>(
        mut self,
        schedule: Result<Schedule>,
        name: impl Into<String>,
        task: impl Task<Args>,
    ) -> Self {
        let name = name.into();
        // A job with a mistake is kept too, so that what follows it is about the right job.
        let schedule = schedule.unwrap_or_else(|error| {
            self.problems.push(about(&name, error.message()));
            Schedule::Every {
                step: Duration::from_secs(1),
                from: 0,
            }
        });
        self.jobs.push(Job::new(name, schedule, task));
        self
    }

    fn change(
        mut self,
        option: &str,
        value: Result<Duration>,
        set: impl FnOnce(&mut Job, Duration),
    ) -> Self {
        match (self.jobs.last_mut(), value) {
            (Some(job), Ok(value)) => set(job, value),
            (Some(job), Err(error)) => {
                let problem = about(&job.name, &format!("{option}: {error}"));
                self.problems.push(problem);
            }
            (None, _) => self.problems.push(Error::invalid(format!(
                "Write `{option}` after the job that it is for."
            ))),
        }
        self
    }
}

fn about(name: &str, problem: &str) -> Error {
    Error::invalid(format!("Job {name:?}: {problem}"))
}

/// One error that tells of all of them.
fn all(mut problems: Vec<Error>) -> Option<Error> {
    if problems.len() < 2 {
        return problems.pop();
    }
    let texts: Vec<&str> = problems.iter().map(Error::message).collect();
    Some(Error::invalid(texts.join("\n")))
}
