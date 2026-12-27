//! A lock that every server using the same database can see.

use crate::{Result, engine::Held};

/// A named lock. It is let go by [`Lock::release`], when it is dropped, or when this program dies.
///
/// ```no_run
/// # async fn example(db: ax1s_db::Db) -> ax1s_db::Result {
/// if let Some(lock) = db.try_lock("nightly report").await? {
///     // Only one server is here.
///     lock.release().await?;
/// }
/// # Ok(()) }
/// ```
#[must_use = "the lock is let go when this is dropped"]
pub struct Lock(pub(crate) Box<dyn Held>);

impl Lock {
    /// Lets it go now, and waits until that is done. Cheaper than dropping it, because the
    /// connection it was on can be used again.
    pub async fn release(self) -> Result {
        self.0.release().await
    }
}
