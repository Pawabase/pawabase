//! A store in one table of a database.

use super::{Answer, Backend, Record, now};
use ax1s_core::Result;
use ax1s_db::{Db, Engine, Sql, sql};
use std::{
    sync::atomic::{AtomicU32, Ordering},
    time::Duration,
};

const TABLE: &str = "
create table if not exists ax1s_auth (
  name text primary key, owner text not null, data text not null,
  version bigint not null, ends bigint not null);
create index if not exists ax1s_auth_owner on ax1s_auth (owner);
create index if not exists ax1s_auth_ends on ax1s_auth (ends);";

/// Names are bytes here: MySQL would not tell `Ada` from `ada`.
const MYSQL: &str = "
create table if not exists ax1s_auth (
  name varbinary(512) primary key, owner varbinary(512) not null,
  data longtext character set utf8mb4 collate utf8mb4_bin not null,
  version bigint not null, ends bigint not null,
  index ax1s_auth_owner (owner), index ax1s_auth_ends (ends));";

pub(super) struct Table {
    db: Db,
    writes: AtomicU32,
}

/// A row. In MySQL the names come back as bytes.
type Row = (Vec<u8>, Vec<u8>, String, i64, i64);

impl Table {
    pub async fn open(db: &Db) -> Result<Self> {
        let table = if db.engine() == Engine::MySql { MYSQL } else { TABLE };
        // Several servers may do this at once, and in some databases one of them then fails.
        let mut tries = 0;
        let there = "select count(*) from ax1s_auth where 1 = 0";
        while db.value::<i64>(Sql::raw(there)).await.is_err() {
            match db.script(table).await {
                Ok(()) => break,
                Err(error) if tries == 5 => return Err(error),
                Err(_) => tries += 1,
            }
            tokio::time::sleep(Duration::from_millis(40 * tries)).await;
        }
        Ok(Self { db: db.clone(), writes: AtomicU32::new(0) })
    }

    /// Names as something every database gives back as bytes.
    fn select(&self) -> Sql {
        Sql::raw(match self.db.engine() {
            Engine::Postgres => {
                "select convert_to(name, 'UTF8'), convert_to(owner, 'UTF8'), data, version, ends \
                 from ax1s_auth where "
            }
            Engine::MySql => "select name, owner, data, version, ends from ax1s_auth where ",
            _ => {
                "select cast(name as blob), cast(owner as blob), data, version, ends \
                 from ax1s_auth where "
            }
        })
    }

    /// Writes, again when others were in the way.
    async fn again<T, F: Future<Output = Result<T>>>(&self, work: impl Fn() -> F) -> Result<T> {
        let mut tries = 0;
        let done = loop {
            match work().await {
                Err(error) if error.code_str() == "retry" && tries < 8 => tries += 1,
                other => break other?,
            }
            tokio::time::sleep(Duration::from_millis(1 << tries)).await;
        };
        if self.writes.fetch_add(1, Ordering::Relaxed) % 64 == 63 {
            self.sweep();
        }
        Ok(done)
    }

    /// Changes rows, and says how many.
    async fn run(&self, query: impl Fn() -> Sql) -> Result<u64> {
        self.again(|| self.db.run(query())).await
    }

    /// Deletes a few of those whose time is over, while the others go on.
    fn sweep(&self) {
        let (db, now) = (self.db.clone(), now());
        let mut query = Sql::raw("delete from ax1s_auth where ");
        match db.engine() {
            Engine::MySql => query += sql!("ends <= {now} limit 500"),
            engine => {
                query += sql!("name in (select name from ax1s_auth where ends <= {now} limit 500");
                query.text(if engine == Engine::Postgres {
                    " for update skip locked)"
                } else {
                    ")"
                });
            }
        }
        tokio::spawn(async move {
            if let Err(error) = db.run(query).await {
                tracing::debug!("old rows of ax1s_auth were not deleted: {error:?}");
            }
        });
    }

    async fn write(&self, record: &Record, over: bool) -> Result<bool> {
        let Record { name, owner, data, version, ends } = record;
        let (engine, now) = (self.db.engine(), now());
        if engine == Engine::MySql && !over {
            self.run(|| sql!("delete from ax1s_auth where name = {name} and ends <= {now}"))
                .await?;
        }
        let changed = self.run(|| {
            let mut query = Sql::raw(match (engine, over) {
                (Engine::MySql, false) => "insert ignore into ax1s_auth ",
                _ => "insert into ax1s_auth ",
            });
            query += sql!(
                "(name, owner, data, version, ends) values ({name}, {owner}, {data}, {version}, {ends})"
            );
            if engine != Engine::MySql {
                query.text(
                    " on conflict (name) do update set owner = excluded.owner, \
                     data = excluded.data, version = excluded.version, ends = excluded.ends",
                );
                if !over {
                    query += sql!(" where ax1s_auth.ends <= {now}");
                }
            } else if over {
                query.text(
                    " as new on duplicate key update owner = new.owner, data = new.data, \
                     version = new.version, ends = new.ends",
                );
            }
            query
        });
        Ok(changed.await? > 0)
    }

    async fn find(&self, name: &str) -> Result<Option<Record>> {
        let now = now();
        let query = self.select() + sql!("name = {name} and ends > {now}");
        Ok(self.db.maybe::<Row>(query).await?.map(record))
    }
}

fn record((name, owner, data, version, ends): Row) -> Record {
    let text = |bytes: Vec<u8>| String::from_utf8_lossy(&bytes).into_owned();
    Record { name: text(name), owner: text(owner), data, version, ends }
}

impl Backend for Table {
    fn add<'a>(&'a self, record: &'a Record) -> Answer<'a, bool> {
        Box::pin(self.write(record, false))
    }

    fn put<'a>(&'a self, record: &'a Record) -> Answer<'a, ()> {
        Box::pin(async { self.write(record, true).await.map(drop) })
    }

    fn get<'a>(&'a self, name: &'a str) -> Answer<'a, Option<Record>> {
        Box::pin(self.find(name))
    }

    fn swap<'a>(&'a self, record: &'a Record) -> Answer<'a, bool> {
        Box::pin(async move {
            let Record { name, data, version, ends, .. } = record;
            let old = version - 1;
            let changed = self.run(|| {
                sql!(
                    "update ax1s_auth set data = {data}, version = {version}, ends = {ends}
                     where name = {name} and version = {old}"
                )
            });
            Ok(changed.await? == 1)
        })
    }

    /// Reads it, and deletes that version: only one can do that.
    fn take<'a>(&'a self, name: &'a str) -> Answer<'a, Option<Record>> {
        Box::pin(async move {
            while let Some(record) = self.find(name).await? {
                let version = record.version;
                let delete =
                    || sql!("delete from ax1s_auth where name = {name} and version = {version}");
                if self.run(delete).await? == 1 {
                    return Ok(Some(record));
                }
            }
            Ok(None)
        })
    }

    fn list<'a>(&'a self, owner: &'a str) -> Answer<'a, Vec<Record>> {
        Box::pin(async move {
            let now = now();
            let query = self.select() + sql!("owner = {owner} and ends > {now}");
            Ok(self.db.all::<Row>(query).await?.into_iter().map(record).collect())
        })
    }

    fn hit<'a>(&'a self, name: &'a str, ends: i64) -> Answer<'a, (i64, i64)> {
        Box::pin(async move {
            let now = now();
            let count = || {
                let mut query = sql!(
                    "insert into ax1s_auth (name, owner, data, version, ends)
                     values ({name}, '', '0', 1, {ends})"
                );
                // In MySQL one after the other, from left to right: `ends` still is the old one
                // when it is looked at for the count.
                let (new, start) = match self.db.engine() {
                    Engine::MySql => ("new.ends", " as new on duplicate key update"),
                    _ => ("excluded.ends", " on conflict (name) do update set"),
                };
                query.text(start);
                query += sql!(
                    " version = case when ax1s_auth.ends <= {now} then 1
                        else ax1s_auth.version + 1 end,
                      ends = case when ax1s_auth.ends <= {now} then "
                );
                query.text(new);
                query.text(" else ax1s_auth.ends end");
                query
            };
            // Everyone gets a number of their own, also when many come at once.
            if self.db.engine() != Engine::MySql {
                let count = || self.db.one(count() + sql!(" returning version, ends"));
                return self.again(count).await;
            }
            let count = || {
                self.db.transaction(async |tx| {
                    tx.run(count()).await?;
                    tx.one(sql!("select version, ends from ax1s_auth where name = {name}")).await
                })
            };
            self.again(count).await
        })
    }
}
