//! Jobs in a table of Postgres, MySQL or SQLite.

mod agenda;
mod open;
mod push;
mod rows;
mod serve;
mod words;

pub use open::OpenDatabase;

use crate::{
    Signal,
    store::{Entry, LOST, whole},
};
use agenda::Agenda;
use ax1s_core::{Id, Result};
use ax1s_db::{Db, Row, Sql};
use serde_json::json;
use std::{sync::Arc, time::Duration};
use words::{Given, Pick, Words, fill};

/// How many jobs one sweep moves at a time. The SQL says the same.
const SWEEP: usize = 1000;

/// Keeps jobs in a database. Open one with [`Queue::db`](crate::Queue::db).
pub struct Database {
    db: Db,
    words: Words,
    waking: Arc<Waking>,
    keep_failed: Duration,
}

/// How workers of this program learn of jobs.
struct Waking {
    signal: Signal,
    agenda: Agenda,
}

impl Waking {
    /// There is a job to take after this long.
    fn wake_for(&self, wait: Duration) {
        if !wait.is_zero() {
            self.agenda.note(wait);
        }
        self.signal.ring();
    }
}

type Job = (Id, u32, u32, String, String, u32, Option<u64>, i32);
type Whole = (Id, String, String, i64, String, i32, u32, u32, String, i64);

impl Database {
    fn new(db: Db, table: &str, poll: Duration, keep_failed: Duration) -> Self {
        let words = Words::new(db.engine(), table);
        let waking = Arc::new(Waking { signal: Signal::new(), agenda: Agenda::new(poll) });
        Self { db, words, waking, keep_failed }
    }

    fn wake_for(&self, wait: Duration) {
        self.waking.wake_for(wait);
    }

    /// Finds jobs and changes them, in one step that no other server can come between.
    async fn pick<T: Row + Send>(
        &self,
        pick: &Pick,
        find: &[&Given],
        set: &[&Given],
        id: impl Fn(&T) -> Id,
    ) -> Result<Vec<T>> {
        let Some(select) = &pick.find else {
            return self.db.all(bind(&pick.change, find, set)).await;
        };
        self.db
            .transaction(async |tx| {
                let found: Vec<T> = tx.all(bind(select, find, &[])).await?;
                if !found.is_empty() {
                    let ids: Vec<_> = found.iter().map(|job| json!({ "id": id(job) })).collect();
                    let ids = serde_json::to_string(&ids)?;
                    tx.run(bind(&pick.change, &[&ids], set)).await?;
                }
                Ok(found)
            })
            .await
    }

    async fn pick_ids(&self, pick: &Pick, find: &[&Given], set: &[&Given]) -> Result<Vec<Id>> {
        let found = self.pick::<(Id,)>(pick, find, set, |(id,)| *id).await?;
        Ok(found.into_iter().map(|(id,)| id).collect())
    }

    /// Moves what is due, and takes back what workers lost.
    async fn sweep(&self) -> Result {
        loop {
            let (waiting, running, now): (Option<i64>, Option<i64>, i64) =
                self.db.one(fill(&self.words.next, &[])).await?;
            let mut more = false;
            if waiting.is_some_and(|due| due <= now) {
                more |= self.pick_ids(&self.words.wake, &[], &[]).await?.len() == SWEEP;
            }
            if running.is_some_and(|due| due <= now) {
                more |= self.pick_ids(&self.words.lost, &[], &[&LOST]).await?.len() == SWEEP;
            }
            if !more {
                // What was due just now is moved, or another server is at it.
                let later = [waiting, running].into_iter().flatten().filter(|due| *due > now).min();
                if let Some(due) = later {
                    self.waking.agenda.note(Duration::from_millis((due - now).unsigned_abs()));
                }
                return Ok(());
            }
        }
    }

    async fn upkeep(&self) -> Result {
        let now = self.waking.agenda.start();
        if now.sweep
            && let Err(error) = self.sweep().await
        {
            // The next one who takes tries again.
            self.waking.agenda.note(Duration::ZERO);
            return Err(error);
        }
        if now.clean {
            self.db.run(fill(&self.words.clean, &[&whole(self.keep_failed)])).await?;
        }
        Ok(())
    }

    async fn entries(&self, sql: Sql) -> Result<Vec<Entry>> {
        self.db.all::<Whole>(sql).await?.into_iter().map(serve::entry).collect()
    }
}

fn bind(words: &str, find: &[&Given], set: &[&Given]) -> Sql {
    fill(words, &[find, set].concat())
}
