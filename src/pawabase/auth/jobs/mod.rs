//! What runs beside requests: sending our emails and cleaning up.

mod letters;
mod sweep;

pub use letters::{QUEUE, send_letters};
pub use sweep::sweep_hourly;
