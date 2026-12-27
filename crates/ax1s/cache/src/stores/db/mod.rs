//! In a table of Postgres, MySQL or SQLite. A read or a write is one statement.

mod query;
mod tables;

use super::not_a_number;
use crate::{
    store::{Answer, Item, Store},
    text::{millis, now},
};
use ax1s_core::{Kind, Result};
use ax1s_db::{Db, Engine, Sql, list, sql};
use std::{
    collections::{BTreeMap, HashMap},
    sync::{
        Arc,
        atomic::{AtomicU64, Ordering::Relaxed},
    },
    time::Duration,
};

/// After this many writes, some entries that expired are deleted.
const SWEEP_EVERY: u64 = 64;
/// How many rows one statement writes. Databases limit the number of values.
const ROWS: usize = 500;

pub(crate) struct DbStore {
    db: Db,
    writes: AtomicU64,
}

struct Row<'a> {
    name: &'a str,
    value: &'a str,
    gone: i64,
}

impl<'a> Row<'a> {
    fn of(item: &'a Item<'_>) -> Self {
        Self { name: item.key, value: &item.value, gone: gone(item.keep) }
    }
}

fn gone(keep: Option<Duration>) -> i64 {
    keep.map_or(i64::MAX, |keep| time().saturating_add_unsigned(millis(keep)))
}

fn time() -> i64 {
    now() as i64
}

impl DbStore {
    pub async fn open(db: &Db) -> Result<Self> {
        tables::make(db).await?;
        Ok(Self { db: db.clone(), writes: AtomicU64::new(0) })
    }

    /// Now and then, deletes some of what expired, without holding up the one that writes.
    fn wrote(&self) {
        if self.writes.fetch_add(1, Relaxed) % SWEEP_EVERY != SWEEP_EVERY - 1 {
            return;
        }
        let db = self.db.clone();
        tokio::spawn(async move {
            for sql in query::sweep(db.engine(), time()) {
                if let Err(error) = db.run(sql).await {
                    tracing::debug!(?error, "Entries that expired are deleted later.");
                }
            }
        });
    }

    async fn set(&self, items: &[Item<'_>]) -> Result {
        // In order of key, so that two servers never wait for each other, and each key once.
        let unique: BTreeMap<&str, &Item> = items.iter().map(|item| (item.key, item)).collect();
        let rows: Vec<Row> = unique.values().map(|item| Row::of(item)).collect();
        let tags = tag_rows(unique.values().copied());
        if tags.is_empty() && rows.len() <= ROWS {
            self.db.run(query::put(self.db.engine(), &rows)).await?;
            return Ok(());
        }
        let engine = self.db.engine();
        let mut statements = put_tags(engine, &tags);
        statements.extend(rows.chunks(ROWS).map(|rows| query::put(engine, rows)));
        self.together(statements).await
    }

    async fn add(&self, item: &Item<'_>) -> Result<bool> {
        let (engine, now) = (self.db.engine(), time());
        let (row, tags) = (Row::of(item), put_tags(engine, &tag_rows([item])));
        if tags.is_empty() && engine != Engine::MySql {
            return Ok(self.db.run(query::add(engine, &row, now)).await? > 0);
        }
        again(|| {
            let expired = (engine == Engine::MySql).then(|| query::remove_expired(row.name, now));
            let (add, tags) = (query::add(engine, &row, now), tags.clone());
            self.db.transaction(async move |tx| {
                if let Some(expired) = expired {
                    tx.run(expired).await?;
                }
                let added = tx.run(add).await? > 0;
                for tags in tags.into_iter().filter(|_| added) {
                    tx.run(tags).await?;
                }
                Ok(added)
            })
        })
        .await
    }

    async fn increment(&self, key: &str, by: i64, keep: Option<Duration>) -> Result<i64> {
        let (gone, now) = (gone(keep), time());
        let increment = query::increment(self.db.engine(), key, by, gone, now);
        if self.db.engine() != Engine::MySql {
            return self.db.value(increment).await;
        }
        let read = sql!("select value from ax1s_cache where name = {key}");
        again(|| {
            let (increment, read) = (increment.clone(), read.clone());
            self.db.transaction(async move |tx| {
                tx.run(increment).await?;
                tx.value(read).await
            })
        })
        .await
    }

    async fn remove_tag(&self, tag: &str) -> Result {
        // Only what we saw is removed: something tagged after this keeps its tag.
        let find = sql!("select name from ax1s_cache_tags where tag = {tag} order by name");
        let names: Vec<Vec<u8>> = self.db.values(find).await?;
        let names: Vec<String> =
            names.into_iter().filter_map(|name| String::from_utf8(name).ok()).collect();
        for names in names.chunks(ROWS) {
            let names = list(names.iter().map(String::as_str));
            self.together(vec![
                sql!("delete from ax1s_cache_tags where tag = {tag} and name in ({names})"),
                sql!("delete from ax1s_cache where name in ({names})"),
            ])
            .await?;
        }
        Ok(())
    }

    /// Runs these as one: all of them, or none.
    async fn together(&self, statements: Vec<Sql>) -> Result {
        again(|| {
            let statements = statements.clone();
            self.db.transaction(async move |tx| {
                for sql in statements {
                    tx.run(sql).await?;
                }
                Ok(())
            })
        })
        .await
    }
}

fn put_tags(engine: Engine, tags: &[(&str, &str, i64)]) -> Vec<Sql> {
    tags.chunks(ROWS).map(|tags| query::put_tags(engine, tags)).collect()
}

/// Tag, name and when it is gone, in one order for everyone, and none twice.
fn tag_rows<'a>(items: impl IntoIterator<Item = &'a Item<'a>>) -> Vec<(&'a str, &'a str, i64)> {
    let mut rows: Vec<_> = items
        .into_iter()
        .flat_map(|item| item.tags.iter().map(|tag| (tag.as_str(), item.key, gone(item.keep))))
        .collect();
    rows.sort_unstable();
    rows.dedup_by_key(|(tag, name, _)| (*tag, *name));
    rows
}

/// Databases may stop one of two that change the same rows. Trying again is all it takes.
async fn again<T, F>(work: impl Fn() -> F) -> Result<T>
where
    F: Future<Output = Result<T>>,
{
    for _ in 0..4 {
        match work().await {
            Err(error) if error.code_str() == "retry" => {
                tokio::time::sleep(Duration::from_millis(fastrand::u64(1..20))).await;
            }
            done => return done,
        }
    }
    work().await
}

impl Store for DbStore {
    fn get<'a>(&'a self, key: &'a str) -> Answer<'a, Option<Arc<str>>> {
        Box::pin(async move {
            let now = time();
            let sql = sql!("select value from ax1s_cache where name = {key} and gone > {now}");
            Ok(self.db.maybe_value::<String>(sql).await?.map(Into::into))
        })
    }

    fn get_many<'a>(&'a self, keys: &'a [&'a str]) -> Answer<'a, Vec<Option<Arc<str>>>> {
        Box::pin(async move {
            let now = time();
            let mut found: HashMap<Vec<u8>, Arc<str>> = HashMap::with_capacity(keys.len());
            for keys in keys.chunks(ROWS) {
                let keys = list(keys.iter().copied());
                let rows = self.db.all::<(Vec<u8>, String)>(sql!(
                    "select name, value from ax1s_cache where name in ({keys}) and gone > {now}"
                ));
                found.extend(rows.await?.into_iter().map(|(name, value)| (name, value.into())));
            }
            Ok(keys.iter().map(|key| found.get(key.as_bytes()).cloned()).collect())
        })
    }

    fn set<'a>(&'a self, items: &'a [Item<'a>]) -> Answer<'a> {
        Box::pin(async move {
            self.set(items).await?;
            self.wrote();
            Ok(())
        })
    }

    fn add<'a>(&'a self, item: Item<'a>) -> Answer<'a, bool> {
        Box::pin(async move {
            let added = self.add(&item).await?;
            self.wrote();
            Ok(added)
        })
    }

    fn increment<'a>(&'a self, key: &'a str, by: i64, keep: Option<Duration>) -> Answer<'a, i64> {
        Box::pin(async move {
            let sum = self.increment(key, by, keep).await.map_err(|error| {
                let too_large = error.source().is_some_and(|e| e.to_string().contains("range"));
                match error.kind() {
                    Kind::Invalid => not_a_number(key),
                    Kind::Internal if too_large => not_a_number(key),
                    _ => error,
                }
            })?;
            self.wrote();
            Ok(sum)
        })
    }

    fn remove<'a>(&'a self, keys: &'a [&'a str]) -> Answer<'a, u64> {
        Box::pin(async move {
            let (mut removed, now) = (0, time());
            for keys in keys.chunks(ROWS) {
                let keys = list(keys.iter().copied());
                let sql = sql!("delete from ax1s_cache where name in ({keys}) and gone > {now}");
                removed += self.db.run(sql).await?;
            }
            Ok(removed)
        })
    }

    fn remove_if<'a>(&'a self, key: &'a str, value: &'a str) -> Answer<'a, bool> {
        Box::pin(async move {
            let sql = sql!("delete from ax1s_cache where name = {key} and value = {value}");
            Ok(self.db.run(sql).await? > 0)
        })
    }

    fn remove_tag<'a>(&'a self, tag: &'a str) -> Answer<'a> {
        Box::pin(self.remove_tag(tag))
    }

    fn clear<'a>(&'a self, prefix: &'a str) -> Answer<'a> {
        Box::pin(async move {
            for table in ["ax1s_cache", "ax1s_cache_tags"] {
                self.db.run(query::clear(self.db.engine(), table, prefix)).await?;
            }
            Ok(())
        })
    }
}
