//! How fast one connection may send: a bucket that fills with time and is emptied by frames.

use std::time::Instant;

use crate::limits::Limits;

/// What one connection may still send, and how often in a row it was refused.
pub struct RateBucket {
    left: f64,
    pub(crate) at: Instant,
    pub(crate) strikes: u32,
}

impl RateBucket {
    /// A full one: a new connection may send a burst at once.
    pub fn new(limits: &Limits) -> Self {
        Self {
            left: limits.burst,
            at: Instant::now(),
            strikes: 0,
        }
    }

    /// Takes one message out. `false` when there is none left, and then it counts as a strike.
    pub fn take(&mut self, limits: &Limits) -> bool {
        let now = Instant::now();
        self.left =
            (self.left + now.duration_since(self.at).as_secs_f64() * limits.rate).min(limits.burst);
        self.at = now;
        if self.left < 1.0 {
            self.strikes += 1;
            return false;
        }
        (self.left, self.strikes) = (self.left - 1.0, 0);
        true
    }

    /// Whether it was refused so often in a row that the connection should end.
    pub fn out(&self, limits: &Limits) -> bool {
        self.strikes >= limits.strikes
    }
}
