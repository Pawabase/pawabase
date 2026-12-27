//! What every AX1S package shares: one error that takes any other, ids that sort by time,
//! durations written as `"5m"`, and waiting longer after each failure.
//!
//! ```
//! use ax1s_core::{Error, OrError, Result};
//!
//! fn withdraw(balance: Option<u64>, amount: u64) -> Result<u64> {
//!     let balance = balance.or_not_found("There is no such account.")?;
//!     if amount > balance {
//!         return Err(Error::conflict("There is not enough money.").code("too_little_money"));
//!     }
//!     Ok(balance - amount)
//! }
//!
//! assert_eq!(withdraw(Some(5), 2).unwrap(), 3);
//! assert_eq!(withdraw(None, 2).unwrap_err().status(), 404);
//! ```

mod backoff;
pub mod duration;
mod error;
mod id;
mod range;
pub mod size;

pub use backoff::Backoff;
pub use duration::IntoDuration;
pub use error::{Error, Kind, OrError, Result};
pub use id::{Id, IdError};
pub use range::ByteRange;
pub use size::IntoSize;
