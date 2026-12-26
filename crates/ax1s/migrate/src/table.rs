//! The table that remembers what ran.

use crate::plan::Migration;
use ax1s_core::{Error, Result};
use ax1s_db::{Db, Engine, Executor, Sql, sql};
use chrono::Utc;
use std::time::Duration;

/// What the table knows of one file.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct Record {
    pub(crate) number: i64,
    pub(crate) name: String,
    pub(crate) checksum: String,
    /// Milliseconds since 1970.
    pub(crate) ran_at: i64,
    /// Empty from the start until the end, where those are not one transaction.
    pub(crate) took_ms: Option<i64>,
}

pub(crate) struct Table<'a> {
    pub(crate) db: &'a Db,
    schema: Option<&'a str>,
    name: &'a str,
    /// Both, as SQL. The parts were checked, so nothing else can be in it.
    sql: Sql,
}

impl<'a> Table<'a> {
    pub(crate) fn new(db: &'a Db, full: &'a str) -> Result<Self> {
        let (schema, name) = match full.split_once('.') {
            Some((schema, name)) => (Some(schema), name),
            None => (None, full),
        };
        let fine = |part: &str| {
            let letters = part.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_');
            letters && part.len() <= 63 && !part.starts_with(|c: char| c.is_ascii_digit())
        };
        if name.is_empty() || !fine(name) || !schema.is_none_or(|s| !s.is_empty() && fine(s)) {
            return Err(Error::invalid(format!(
                "{full:?} cannot be the name of a table."
            )));
        }
        Ok(Self {
            db,
            schema,
            name,
            sql: Sql::raw(full),
        })
    }

    pub(crate) async fn exists(&self) -> Result<bool> {
        let (schema, name) = (self.schema, self.name);
        let count = match self.db.engine() {
            // Names without quotes are kept in small letters there.
            Engine::Postgres => {
                let full = self.sql.as_str();
                sql!("select count(*) from (select to_regclass({full}) as t) x where t is not null")
            }
            Engine::MySql => sql!(
                "select count(*) from information_schema.tables \
                 where table_schema = coalesce({schema}, database()) and table_name = {name}"
            ),
            _ => sql!(
                "select count(*) from {Sql::raw(schema.unwrap_or(\"main\"))}.sqlite_master \
                 where type = 'table' and lower(name) = lower({name})"
            ),
        };
        Ok(self.db.value::<i64>(count).await? > 0)
    }

    pub(crate) async fn create(&self) -> Result {
        let create = format!(
            "create table if not exists {} (
                number bigint not null primary key,
                name varchar(255) not null,
                checksum varchar(64) not null,
                ran_at bigint not null,
                took_ms bigint
            )",
            self.sql.as_str()
        );
        self.db.script(&create).await
    }

    /// In the order of their numbers.
    pub(crate) async fn records(&self) -> Result<Vec<Record>> {
        let query =
            sql!("select number, name, checksum, ran_at, took_ms from {self.sql} order by number");
        let rows: Vec<(i64, String, String, i64, Option<i64>)> = self.db.all(query).await?;
        let record = |(number, name, checksum, ran_at, took_ms)| Record {
            number,
            name,
            checksum,
            ran_at,
            took_ms,
        };
        Ok(rows.into_iter().map(record).collect())
    }

    /// Writes down that a file ran, or, without a time, that it is running.
    pub(crate) async fn remember(
        &self,
        on: &dyn Executor,
        file: &Migration,
        took: Option<Duration>,
    ) -> Result {
        let (now, took) = (Utc::now().timestamp_millis(), took.map(millis));
        on.run(sql!(
            "insert into {self.sql} (number, name, checksum, ran_at, took_ms) \
             values ({file.number}, {file.file}, {file.checksum}, {now}, {took})"
        ))
        .await
        .map(drop)
    }

    /// Sets how long it took. Without a time, it counts as not finished.
    pub(crate) async fn set_took(&self, number: i64, took: Option<Duration>) -> Result {
        let took = took.map(millis);
        self.db
            .run(sql!(
                "update {self.sql} set took_ms = {took} where number = {number}"
            ))
            .await
            .map(drop)
    }

    pub(crate) async fn forget(&self, on: &dyn Executor, number: i64) -> Result {
        on.run(sql!("delete from {self.sql} where number = {number}"))
            .await
            .map(drop)
    }
}

fn millis(took: Duration) -> i64 {
    i64::try_from(took.as_millis()).unwrap_or(i64::MAX)
}
