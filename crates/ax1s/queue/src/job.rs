//! What makes a type a job.

use ax1s_core::{Error, Result};
use serde::{Serialize, de::DeserializeOwned};
use std::time::Duration;

/// Something to be done later. Write `#[derive(Job)]` beside serde's two.
///
/// ```
/// use ax1s_queue::Job;
/// use serde::{Deserialize, Serialize};
///
/// #[derive(Serialize, Deserialize, Job)]
/// #[job(name = "resize", queue = "pictures", retries = 5, timeout = "2m")]
/// struct ResizePicture {
///     path: String,
/// }
///
/// assert_eq!(ResizePicture::NAME, "resize");
/// ```
///
/// The name is kept with every job. When you rename the struct, give it the old name with
/// `#[job(name = "...")]`, or jobs pushed before find no handler.
#[diagnostic::on_unimplemented(
    message = "`{Self}` is not a job",
    note = "write `#[derive(Serialize, Deserialize, Job)]` on `{Self}`"
)]
pub trait Job: Serialize + DeserializeOwned + Send + 'static {
    /// The name it is kept under. The derive uses the name of the type.
    const NAME: &'static str;
    /// The queue it goes to.
    const QUEUE: &'static str = "default";
    /// How often it is tried again after it failed the first time.
    const RETRIES: u16 = 3;
    /// How long one try may take. `None` leaves it to the worker.
    const TIMEOUT: Option<Duration> = None;
}

/// Names go into keys and columns of the stores: not empty, not long, and on one line.
pub(crate) fn check(what: &str, text: &str, longest: usize) -> Result {
    if text.is_empty() || text.len() > longest || text.chars().any(char::is_control) {
        return Err(Error::invalid(format!(
            "{text:?} cannot be {what}. Use 1 to {longest} bytes, on one line."
        )));
    }
    Ok(())
}
