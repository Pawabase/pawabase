//! When to look for jobs that are due, so that not every `take` has to.

use parking_lot::Mutex;
use std::time::Duration;
use tokio::time::Instant;

/// How often failed jobs that are too old are removed.
const CLEAN: Duration = Duration::from_secs(60);

pub struct Agenda {
    /// Other servers push delayed jobs too, so it looks at least this often.
    pub poll: Duration,
    times: Mutex<(Instant, Instant)>,
}

/// What is to be done now.
pub struct Now {
    pub sweep: bool,
    pub clean: bool,
}

impl Agenda {
    pub fn new(poll: Duration) -> Self {
        let now = Instant::now();
        Self { poll, times: Mutex::new((now, now)) }
    }

    /// What is to be done now. It counts as done, so that only one worker does it.
    pub fn start(&self) -> Now {
        let now = Instant::now();
        let (sweep, clean) = &mut *self.times.lock();
        let start = Now { sweep: *sweep <= now, clean: *clean <= now };
        if start.sweep {
            *sweep = now + self.poll;
        }
        if start.clean {
            *clean = now + CLEAN;
        }
        start
    }

    /// Something is due after this long.
    pub fn note(&self, wait: Duration) {
        // The database counts in milliseconds, and may round down.
        let due = crate::task::after(wait + Duration::from_millis(1));
        let sweep = &mut self.times.lock().0;
        *sweep = due.min(*sweep);
    }

    pub fn next(&self) -> Duration {
        self.times.lock().0.saturating_duration_since(Instant::now())
    }
}
