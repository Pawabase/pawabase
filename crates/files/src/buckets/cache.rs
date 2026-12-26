//! Every bucket in memory, so that a request does not read the database to learn its rules.

use std::{
    collections::HashMap,
    sync::Arc,
    time::{Duration, Instant},
};

use deadpool_postgres::GenericClient;
use kernel::{Error, Result};

use crate::{
    buckets::model::{Bucket, COLUMNS},
    state::Files,
};

/// How old the copy may be. Another server of the project may have changed a bucket, so a change
/// is seen everywhere within this time.
const FRESH: Duration = Duration::from_secs(10);

/// All buckets as they were read at one moment.
pub struct Buckets {
    pub(crate) at: Instant,
    pub(crate) all: HashMap<String, Arc<Bucket>>,
}

impl Buckets {
    /// Reads them all. A project has few buckets, so this is one small query.
    pub async fn load(client: &impl GenericClient) -> Result<Self> {
        let rows = client
            .query(&format!("SELECT {COLUMNS} FROM files.buckets"), &[])
            .await?;
        Ok(Self {
            at: Instant::now(),
            all: rows
                .iter()
                .map(|r| {
                    let b = Bucket::from(r);
                    (b.name.clone(), Arc::new(b))
                })
                .collect(),
        })
    }

    /// All of them by name.
    pub fn list(&self) -> Vec<Arc<Bucket>> {
        let mut all: Vec<_> = self.all.values().cloned().collect();
        all.sort_by(|a, b| a.name.cmp(&b.name));
        all
    }
}

impl Files {
    /// The buckets, read again when the copy is older than [`FRESH`].
    pub async fn buckets(&self) -> Result<Arc<Buckets>> {
        if self.buckets.load().at.elapsed() > FRESH {
            self.read_buckets().await?;
        }
        Ok(self.buckets.load_full())
    }

    /// Reads the buckets now. Called after each change made here.
    pub async fn read_buckets(&self) -> Result<()> {
        self.buckets
            .store(Arc::new(Buckets::load(&self.app.db().await?).await?));
        Ok(())
    }

    /// One bucket by name, or a 404.
    pub async fn bucket(&self, name: &str) -> Result<Arc<Bucket>> {
        self.buckets()
            .await?
            .all
            .get(name)
            .cloned()
            .ok_or_else(|| Error::not_found(format!("There is no bucket called \"{name}\".")))
    }
}
