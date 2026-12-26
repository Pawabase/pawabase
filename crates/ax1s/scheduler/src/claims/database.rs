//! Claims in a database: Postgres, MySQL or SQLite.

use super::{Answer, Claim, Claims, IntoClaims, Reply};
use ax1s_core::{Error, Result};
use ax1s_db::{Db, Engine, Sql, sql};
use std::{
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::sync::{Mutex, OnceCell};

/// How often one server removes what is old.
const CLEAN_EVERY: Duration = Duration::from_secs(60);

/// Claims in a database that all servers use.
///
/// `once_across(&db)` is enough. Use this to choose the names of the tables, which are
/// `_schedule_times` and `_schedule_leases` otherwise and are made when they are first needed:
///
/// ```no_run
/// use ax1s_core::Result;
/// use ax1s_scheduler::{Database, Scheduler};
///
/// # async fn beat() -> Result { Ok(()) }
/// # async fn start(db: ax1s_db::Db) -> Result {
/// Scheduler::new()
///     .once_across(Database::new(&db).table("shop_schedule"))
///     .every("30s", "heartbeat", beat)
///     .run()
///     .await
/// # }
/// ```
pub struct Database {
    db: Db,
    table: String,
    made: OnceCell<()>,
    cleaned: Mutex<Option<Instant>>,
}

impl Database {
    /// Claims in this database.
    pub fn new(db: &Db) -> Self {
        Self {
            db: db.clone(),
            table: "_schedule".into(),
            made: OnceCell::new(),
            cleaned: Mutex::new(None),
        }
    }

    /// What the names of the two tables begin with. Programs that share a database, and have jobs
    /// with the same names, need one of their own.
    pub fn table(mut self, name: impl Into<String>) -> Self {
        self.table = name.into();
        self
    }

    fn times(&self) -> Sql {
        Sql::raw(format!("{}_times", self.table))
    }

    fn leases(&self) -> Sql {
        Sql::raw(format!("{}_leases", self.table))
    }

    /// The clock of the database, in milliseconds since 1970, so that those of the servers do not
    /// matter.
    fn now(&self) -> Sql {
        Sql::raw(match self.db.engine() {
            Engine::Postgres => "cast(extract(epoch from clock_timestamp()) * 1000 as bigint)",
            Engine::MySql => "cast(unix_timestamp(now(3)) * 1000 as signed)",
            _ => "cast((julianday('now') - 2440587.5) * 86400000 as integer)",
        })
    }

    async fn make(&self) -> Result {
        let table = &self.table;
        let letters = table
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.'));
        if table.is_empty() || !letters {
            return Err(Error::invalid(format!(
                "{table:?} cannot be the name of a table."
            )));
        }
        // Names of jobs are compared letter by letter, also in MySQL.
        let text = match self.db.engine() {
            Engine::MySql => "varchar(200) character set utf8mb4 collate utf8mb4_bin",
            _ => "varchar(200)",
        };
        let script = format!(
            "create table if not exists {table}_times (
                job {text} not null, planned bigint not null, owner varchar(26) not null,
                expires bigint not null, primary key (job, planned)
            );
            create table if not exists {table}_leases (
                job {text} not null primary key, owner varchar(26) not null,
                expires bigint not null
            );"
        );
        // Two servers that make the same table at once get in each other's way in Postgres.
        let lock = self.db.lock(&format!("ax1s-scheduler:{table}")).await?;
        self.db.script(&script).await?;
        lock.release().await
    }

    /// Takes a time. The key of the table lets only one have it.
    async fn take_time(&self, claim: &Claim, time: i64) -> Result<bool> {
        let (table, now, job, owner) = (self.times(), self.now(), &claim.job, &claim.owner);
        let until = millis(claim.remember);
        let taken = Sql::raw(match self.db.engine() {
            // Changing a row into itself is doing nothing.
            Engine::MySql => "on duplicate key update job = job",
            _ => "on conflict (job, planned) do nothing",
        });
        self.db
            .run(sql!(
                "insert into {table} (job, planned, owner, expires) \
                 values ({job}, {time}, {owner}, {now} + {until}) {taken}"
            ))
            .await?;
        let who = sql!("select owner from {table} where job = {job} and planned = {time}");
        Ok(self.db.maybe_value::<String>(who).await?.as_ref() == Some(owner))
    }

    /// Takes the job, if nobody holds it or the one who did is gone. One statement, so two servers
    /// cannot both see it free.
    async fn take_lease(&self, claim: &Claim) -> Result<bool> {
        let (table, now, job, owner) = (self.leases(), self.now(), &claim.job, &claim.owner);
        let lease = millis(claim.lease);
        let taken = match self.db.engine() {
            // Goes from left to right: the second line sees what the first one did.
            Engine::MySql => sql!(
                "on duplicate key update owner = if(expires < {now}, values(owner), owner), \
                 expires = if(owner = values(owner), values(expires), expires)"
            ),
            _ => sql!(
                "on conflict (job) do update set owner = excluded.owner, \
                 expires = excluded.expires where {table}.expires < {now}"
            ),
        };
        self.db
            .run(sql!(
                "insert into {table} (job, owner, expires) \
                 values ({job}, {owner}, {now} + {lease}) {taken}"
            ))
            .await?;
        let who = sql!("select owner from {table} where job = {job}");
        Ok(self.db.maybe_value::<String>(who).await?.as_ref() == Some(owner))
    }

    async fn clean(&self) -> Result {
        // Another run is doing it if this is locked.
        let Ok(mut cleaned) = self.cleaned.try_lock() else {
            return Ok(());
        };
        if cleaned.is_some_and(|last| last.elapsed() < CLEAN_EVERY) {
            return Ok(());
        }
        for table in [self.times(), self.leases()] {
            self.db
                .run(sql!("delete from {table} where expires < {self.now()}"))
                .await?;
        }
        *cleaned = Some(Instant::now());
        Ok(())
    }
}

fn millis(duration: Duration) -> i64 {
    // Half of what fits, so that it can still be added to a time.
    i64::try_from(duration.as_millis())
        .unwrap_or(i64::MAX)
        .min(i64::MAX / 2)
}

impl Claims for Database {
    fn claim<'a>(&'a self, claim: &'a Claim) -> Reply<'a, Answer> {
        Box::pin(async {
            self.made.get_or_try_init(|| self.make()).await?;
            if let Err(error) = self.clean().await {
                tracing::warn!(?error, "old claims could not be removed");
            }
            if let Some(time) = claim.time
                && !self.take_time(claim, time).await?
            {
                return Ok(Answer::Taken);
            }
            if self.take_lease(claim).await? {
                return Ok(Answer::Yours);
            }
            if let Some(time) = claim.time {
                let (table, job, owner) = (self.times(), &claim.job, &claim.owner);
                let undo = sql!(
                    "delete from {table} \
                     where job = {job} and planned = {time} and owner = {owner}"
                );
                self.db.run(undo).await?;
            }
            Ok(Answer::Busy)
        })
    }

    fn extend<'a>(&'a self, claim: &'a Claim) -> Reply<'a, bool> {
        Box::pin(async {
            let (table, now, job, owner) = (self.leases(), self.now(), &claim.job, &claim.owner);
            let lease = millis(claim.lease);
            let extended = sql!(
                "update {table} set expires = {now} + {lease} \
                 where job = {job} and owner = {owner}"
            );
            // Without a row it ran out and was cleaned up. If nobody came, it is ours again.
            Ok(self.db.run(extended).await? > 0 || self.take_lease(claim).await?)
        })
    }

    fn release<'a>(&'a self, claim: &'a Claim) -> Reply<'a, ()> {
        Box::pin(async {
            let (table, job, owner) = (self.leases(), &claim.job, &claim.owner);
            let release = sql!("delete from {table} where job = {job} and owner = {owner}");
            self.db.run(release).await.map(drop)
        })
    }
}

impl IntoClaims for &Db {
    fn into_claims(self) -> Arc<dyn Claims> {
        Arc::new(Database::new(self))
    }
}

impl IntoClaims for Db {
    fn into_claims(self) -> Arc<dyn Claims> {
        Arc::new(Database::new(&self))
    }
}
