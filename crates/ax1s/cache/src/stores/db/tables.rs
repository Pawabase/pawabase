//! The two tables: what is kept, and which tags it has.

use ax1s_core::Result;
use ax1s_db::{Db, Engine, Sql};
use std::time::Duration;

/// Postgres need not write a cache to its log; after a crash it starts empty.
const POSTGRES: &str = "
create unlogged table if not exists ax1s_cache (
  name text primary key, value text not null, gone bigint not null);
create index if not exists ax1s_cache_gone on ax1s_cache (gone);
create unlogged table if not exists ax1s_cache_tags (
  tag text not null, name text not null, gone bigint not null, primary key (tag, name));
create index if not exists ax1s_cache_tags_gone on ax1s_cache_tags (gone);";

const SQLITE: &str = "
create table if not exists ax1s_cache (
  name text primary key, value text not null, gone bigint not null);
create index if not exists ax1s_cache_gone on ax1s_cache (gone);
create table if not exists ax1s_cache_tags (
  tag text not null, name text not null, gone bigint not null, primary key (tag, name));
create index if not exists ax1s_cache_tags_gone on ax1s_cache_tags (gone);";

/// Names are bytes here: MySQL would not tell `Ada` from `ada`, nor allow keys this long.
const MYSQL: &str = "
create table if not exists ax1s_cache (
  name varbinary(512) primary key,
  value longtext character set utf8mb4 collate utf8mb4_bin not null,
  gone bigint not null, index ax1s_cache_gone (gone));
create table if not exists ax1s_cache_tags (
  tag varbinary(512) not null, name varbinary(512) not null,
  gone bigint not null, primary key (tag, name), index ax1s_cache_tags_gone (gone));";

/// Makes them if they are not there. Several servers may do this at once, and in some databases
/// one of them then fails, so it is tried again.
pub(super) async fn make(db: &Db) -> Result {
    let there = "select count(*) from ax1s_cache_tags where 1 = 0";
    let tables = match db.engine() {
        Engine::Postgres => POSTGRES,
        Engine::MySql => MYSQL,
        _ => SQLITE,
    };
    let mut tries = 0;
    loop {
        if db.value::<i64>(Sql::raw(there)).await.is_ok() {
            return Ok(());
        }
        match db.script(tables).await {
            Ok(()) => return Ok(()),
            Err(error) if tries == 5 => return Err(error),
            Err(_) => tries += 1,
        }
        tokio::time::sleep(Duration::from_millis(40 * tries)).await;
    }
}
