//! All live queries of this server, and waking those whose table changed.

use std::{
    collections::HashMap,
    sync::{Arc, Mutex, atomic::AtomicU64},
};

use tokio::sync::Semaphore;

use crate::{live::group::QueryGroup, locks::held};

/// Readings at once, so that a busy table does not take every connection to the database.
const READINGS_AT_ONCE: usize = 6;

/// All live queries of this server.
pub struct Live {
    pub(crate) groups: Mutex<HashMap<String, Arc<QueryGroup>>>,
    pub(crate) reading: Semaphore,
    pub sent: AtomicU64,
}

impl Default for Live {
    fn default() -> Self {
        Self {
            groups: Mutex::default(),
            reading: Semaphore::new(READINGS_AT_ONCE),
            sent: AtomicU64::new(0),
        }
    }
}

impl Live {
    /// How many live queries are open.
    pub fn len(&self) -> usize {
        held(&self.groups)
            .values()
            .map(|g| held(&g.holders).len())
            .sum()
    }

    /// A table changed.
    pub fn changed(&self, table: &str) {
        for group in held(&self.groups)
            .values()
            .filter(|g| g.asked.table == table)
        {
            group.touch();
        }
    }

    /// Changes were missed: any table may have changed.
    pub fn all_changed(&self) {
        for group in held(&self.groups).values() {
            group.touch();
        }
    }
}
