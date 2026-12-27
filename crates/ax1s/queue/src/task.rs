//! What a handler gets: the job, and what it may say about its run.

use ax1s_core::{Error, Id, IntoDuration, Result};
use parking_lot::Mutex;
use std::{
    any::{Any, TypeId, type_name},
    collections::HashMap,
    fmt,
    ops::Deref,
    sync::{
        Arc,
        atomic::{AtomicBool, AtomicU8, Ordering::Relaxed},
    },
    time::Duration,
};
use tokio::{sync::Notify, time::Instant};

/// Shared things given to the worker with [`Worker::with`](crate::Worker::with), one of each type.
pub(crate) type Shared = HashMap<TypeId, Box<dyn Any + Send + Sync>>;

/// A job while it runs. It can be used like the job itself: `task.to` is the job's `to`.
///
/// ```
/// use ax1s_queue::{Error, Job, Result, Task};
/// # #[derive(serde::Serialize, serde::Deserialize, Job)]
/// # struct Invoice { to: String }
/// # async fn send(to: &str) -> Result { Ok(()) }
///
/// async fn send_invoice(task: Task<Invoice>) -> Result {
///     if !task.to.contains('@') {
///         return Err(task.give_up(Error::invalid("This is not an email address.")));
///     }
///     send(&task.to).await // an error tries again later
/// }
/// ```
pub struct Task<J> {
    job: J,
    id: Id,
    attempt: u32,
    life: Arc<Life>,
    shared: Arc<Shared>,
}

impl<J> Task<J> {
    /// A task that no worker gave out, to call a handler in a test.
    pub fn new(job: J) -> Self {
        let life = Arc::new(Life::new(Duration::from_secs(3600)));
        Self { job, id: Id::new(), attempt: 1, life, shared: Arc::default() }
    }

    pub(crate) fn of(job: J, id: Id, attempt: u32, life: Arc<Life>, shared: Arc<Shared>) -> Self {
        Self { job, id, attempt, life, shared }
    }

    /// The id it got when it was pushed. It is the same at every try, so it is a good key for
    /// services that promise to do the same thing only once.
    pub fn id(&self) -> Id {
        self.id
    }

    /// Which try this is, from 1.
    pub fn attempt(&self) -> u32 {
        self.attempt
    }

    /// Lets this try run for at least this long from now, whatever its timeout was.
    ///
    /// Only for the timeout: that no other worker takes the job is seen to without you.
    pub fn extend(&self, time: impl IntoDuration) {
        self.life.extend(time.into_duration());
    }

    /// Says that trying again is of no use. Return the error it gives back.
    ///
    /// ```
    /// # use ax1s_queue::{Result, Task};
    /// fn read(task: &Task<String>) -> Result<u32> {
    ///     task.parse().map_err(|error| task.give_up(error))
    /// }
    /// ```
    #[must_use = "return this error from the handler"]
    pub fn give_up(&self, error: impl Into<Error>) -> Error {
        self.life.hopeless.store(true, Relaxed);
        error.into()
    }

    /// If this try fails, the next one comes after this long, and not when the worker's
    /// [`backoff`](crate::Worker::backoff) says: for a service that told you when to come back.
    pub fn again_in(&self, time: impl IntoDuration) {
        *self.life.again.lock() = Some(time.into_duration());
    }

    /// Something the worker was given with [`Worker::with`](crate::Worker::with).
    pub fn get<T: Send + Sync + 'static>(&self) -> Result<&T> {
        let found = self.shared.get(&TypeId::of::<T>()).and_then(|thing| thing.downcast_ref());
        found.ok_or_else(|| {
            let name = type_name::<T>();
            Error::internal(format!("The worker has no {name}. Give it one with .with(..)."))
        })
    }

    /// The job alone, to take it apart.
    pub fn into_inner(self) -> J {
        self.job
    }
}

impl<J> Deref for Task<J> {
    type Target = J;

    fn deref(&self) -> &J {
        &self.job
    }
}

impl<J: fmt::Debug> fmt::Debug for Task<J> {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Task")
            .field("id", &self.id)
            .field("attempt", &self.attempt)
            .field("job", &self.job)
            .finish()
    }
}

/// Why a try is stopped from outside.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum Stop {
    /// The job was cancelled, or another worker has it now.
    Lost = 1,
    /// This worker is stopping.
    Closing = 2,
    /// It ran too long.
    Timeout = 3,
}

/// What the worker, the handler and the lease keeper share about one try.
pub(crate) struct Life {
    deadline: Mutex<Instant>,
    hopeless: AtomicBool,
    again: Mutex<Option<Duration>>,
    stop: AtomicU8,
    changed: Notify,
}

impl Life {
    pub fn new(timeout: Duration) -> Self {
        Self {
            deadline: Mutex::new(after(timeout)),
            hopeless: AtomicBool::new(false),
            again: Mutex::new(None),
            stop: AtomicU8::new(0),
            changed: Notify::new(),
        }
    }

    pub fn hopeless(&self) -> bool {
        self.hopeless.load(Relaxed)
    }

    pub fn give_up(&self) {
        self.hopeless.store(true, Relaxed);
    }

    /// What the handler said about the next try.
    pub fn again(&self) -> Option<Duration> {
        *self.again.lock()
    }

    fn extend(&self, time: Duration) {
        let mut deadline = self.deadline.lock();
        *deadline = after(time).max(*deadline);
    }

    pub fn stop(&self, why: Stop) {
        self.stop.store(why as u8, Relaxed);
        self.changed.notify_one();
    }

    /// Waits until this try has to stop.
    pub async fn over(&self) -> Stop {
        loop {
            match self.stop.load(Relaxed) {
                1 => return Stop::Lost,
                2 => return Stop::Closing,
                _ => {}
            }
            let deadline = *self.deadline.lock();
            if deadline <= Instant::now() {
                return Stop::Timeout;
            }
            // A deadline that moved meanwhile is seen when the old one is reached.
            tokio::select! {
                () = self.changed.notified() => {}
                () = tokio::time::sleep_until(deadline) => {}
            }
        }
    }
}

/// This long from now, or in a year when that is too far for the clock.
pub(crate) fn after(time: Duration) -> Instant {
    const YEAR: Duration = Duration::from_secs(365 * 24 * 60 * 60);
    Instant::now() + time.min(YEAR)
}
