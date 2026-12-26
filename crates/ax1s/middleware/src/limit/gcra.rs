//! The arithmetic of limits: GCRA, which needs only one number for each caller.
//!
//! Every request costs `step` of time, and nobody may owe more than `window`. What is owed goes down
//! by itself, so requests come back one at a time instead of all at once when a minute is over.

use std::time::Duration;

/// How much is allowed. Times are in microseconds.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct Rate {
    pub(crate) count: u64,
    pub(crate) step: u64,
}

/// What came out for one request.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) struct Decision {
    pub(crate) allowed: bool,
    /// How many more are allowed right now.
    pub(crate) remaining: u64,
    /// When everything is allowed again.
    pub(crate) reset: Duration,
    /// When the next one is allowed. Zero if that is now.
    pub(crate) retry: Duration,
}

impl Rate {
    #[track_caller]
    pub(crate) fn new(count: u32, window: Duration) -> Self {
        assert!(count > 0, "A limit must allow at least one request.");
        let micros = u64::try_from(window.as_micros())
            .unwrap_or(u64::MAX)
            .min(YEAR);
        let count = u64::from(count);
        assert!(
            micros >= count,
            "This limit is more than a million requests a second."
        );
        Self {
            count,
            step: micros / count,
        }
    }

    pub(crate) fn window(self) -> u64 {
        self.step * self.count
    }

    /// Whether one more is allowed for who owes this much, and what is owed then.
    pub(crate) fn ask(self, owed: u64) -> (bool, u64) {
        let more = owed.saturating_add(self.step);
        if more > self.window() {
            (false, owed)
        } else {
            (true, more)
        }
    }

    /// Says it in the words of the headers. `owed` is what is owed after the request.
    pub(crate) fn decision(self, allowed: bool, owed: u64) -> Decision {
        let room = self.window().saturating_sub(owed);
        let retry = if allowed {
            0
        } else {
            self.step.saturating_sub(room)
        };
        Decision {
            allowed,
            remaining: room / self.step,
            reset: Duration::from_micros(owed),
            retry: Duration::from_micros(retry),
        }
    }
}

/// The longest window. Longer ones would not fit in the numbers of Redis.
const YEAR: u64 = 366 * 24 * 3600 * 1_000_000;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_burst_then_one_at_a_time() {
        let rate = Rate::new(3, Duration::from_secs(60));
        let mut owed = 0;
        for left in [2, 1, 0] {
            let (allowed, now) = rate.ask(owed);
            owed = now;
            let decision = rate.decision(allowed, owed);
            assert!(allowed);
            assert_eq!(decision.remaining, left);
        }
        assert_eq!(rate.ask(owed), (false, owed));
        let decision = rate.decision(false, owed);
        assert_eq!(
            (decision.retry.as_secs(), decision.reset.as_secs()),
            (20, 60)
        );
        assert!(rate.ask(owed - 20_000_000).0);
        assert!(!rate.ask(owed - 19_999_999).0);
    }
}
