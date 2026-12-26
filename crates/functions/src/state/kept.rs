//! Something read from the database and kept until it changes.

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use kernel::Result;

use crate::state::lock;

/// A value and when it was read. The count tells a read that began before a change from one after.
pub struct Kept<T> {
    pub value: Mutex<Option<(Instant, Arc<T>)>>,
    pub changes: AtomicU64,
}
impl<T> Default for Kept<T> {
    fn default() -> Self {
        Self {
            value: Mutex::default(),
            changes: AtomicU64::new(0),
        }
    }
}
impl<T> Kept<T> {
    /// Drops the value: the next one who asks reads it again.
    pub fn forget(&self) {
        self.changes.fetch_add(1, Ordering::AcqRel);
        *lock(&self.value) = None;
    }
    /// The value, read with `read` when it is not here or a minute old.
    pub async fn get(&self, read: impl Future<Output = Result<T>>) -> Result<Arc<T>> {
        // read again now and then, should news of a change ever be missed
        if let Some((at, value)) = &*lock(&self.value)
            && at.elapsed() < Duration::from_secs(60)
        {
            return Ok(value.clone());
        }
        let changes = self.changes.load(Ordering::Acquire);
        let value = Arc::new(read.await?);
        let mut held = lock(&self.value);
        if self.changes.load(Ordering::Acquire) == changes {
            *held = Some((Instant::now(), value.clone()));
        }
        Ok(value)
    }
}
