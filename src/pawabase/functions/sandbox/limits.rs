//! What a function may use, and the ways a call can go wrong.

use std::time::Duration;

/// What one call may use, and how many calls run side by side.
#[derive(Clone, Debug)]
pub struct Limits {
    /// Memory of one call, in bytes. A call that asks for more is ended.
    pub memory: usize,
    /// How long a call may take, waiting for a place included. A call may ask for less, not more.
    pub time: Duration,
    /// How many run at once; the others wait for a place.
    pub at_once: usize,
    /// Whether functions may reach this machine and the private network. Only for development.
    pub private_network: bool,
    /// The largest answer, in bytes.
    pub max_answer: usize,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            memory: 64 << 20,
            time: Duration::from_secs(30),
            at_once: 16,
            private_network: false,
            max_answer: 8 << 20,
        }
    }
}

/// Why there is no answer. The messages in `Crashed` are for whoever wrote the function.
#[derive(Debug)]
pub enum Failure {
    /// It ran longer than it may.
    Time,
    /// No place came free in time.
    Busy,
    /// The sandbox was ended before it answered: out of memory, or a crash.
    Crashed(String),
    /// The answer is larger than [`Limits::max_answer`].
    TooLarge,
}
