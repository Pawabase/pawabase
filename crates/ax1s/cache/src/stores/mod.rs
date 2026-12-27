//! The places a cache can keep things.

#[cfg(feature = "db")]
pub(crate) mod db;
pub(crate) mod memory;
#[cfg(feature = "redis")]
pub(crate) mod redis;

use ax1s_core::Error;

fn not_a_number(key: &str) -> Error {
    Error::invalid(format!("What is kept as {key:?} is not a whole number, or it is too large."))
}
