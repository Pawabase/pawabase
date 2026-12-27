//! What only Postgres can do.
#![cfg(feature = "postgres")]

use ax1s_core::Kind;
use ax1s_db::{Db, Options, Record, Refused, Result, sql};
use std::{env, time::Duration};

fn options() -> Options {
    let url = env::var("AX1S_POSTGRES");
    Db::options(url.unwrap_or_else(|_| "postgres://postgres@127.0.0.1:15501/ax1s".into()))
}

fn name() -> String {
    format!("t{}", ax1s_core::Id::new().to_string().to_lowercase())
}

#[tokio::test]
async fn a_transaction_you_end_yourself() -> Result {
    // One connection: if a dropped transaction kept it, the next one would wait for ever.
    let db = options().connections(1).timeout("3s").connect().await?;
    let table = name();
    db.script(&format!("create table {table} (n int unique not null)")).await?;
    let insert = |n: i32| ax1s_db::Sql::numbered(format!("insert into {table} values ($1)"), &[&n]);

    let same: i32 = db.value(sql!("select pg_backend_pid()")).await?;
    let tx = db.begin().await?;
    tx.run(insert(1)).await?;
    drop(tx);
    let tx = db.begin().await?;
    tx.run(insert(2)).await?;
    tx.commit().await?;
    let tx = db.begin().await?;
    tx.run(insert(3)).await?;
    tx.undo().await?;
    let all: Vec<i32> = db.values(ax1s_db::Sql::raw(format!("select n from {table}"))).await?;
    assert_eq!(all, [2]);
    assert_eq!(db.value::<i32>(sql!("select pg_backend_pid()")).await?, same);

    let error = db.run(insert(2)).await.unwrap_err();
    assert_eq!((error.kind(), error.code_str()), (Kind::Conflict, "unique"));
    let said = error.downcast_ref::<Refused>().unwrap();
    assert_eq!((said.code.as_str(), said.table.as_deref()), ("23505", Some(table.as_str())));
    assert!(said.detail.as_ref().unwrap().contains("(n)=(2)"));
    db.script(&format!("drop table {table}")).await
}

#[tokio::test]
async fn settings_of_every_connection() -> Result {
    let db = options()
        .setting("application_name", "a shop")
        .setting("search_path", "pg_catalog")
        .setting("statement_timeout", 100)
        .connect()
        .await?;
    let row: Record = db
        .one(sql!("select current_setting('application_name') a, current_setting('search_path') b"))
        .await?;
    assert_eq!(
        (row.get::<_, String>("a"), row.get::<_, String>(1)),
        ("a shop".into(), "pg_catalog".into())
    );
    let error = db.run(sql!("select pg_sleep(3)")).await.unwrap_err();
    assert_eq!(error.kind(), Kind::Timeout);
    Ok(())
}

#[tokio::test]
async fn hearing_what_others_say() -> Result {
    let db = options().connect().await?;
    let channel = name();
    let mut news = db.listen(&channel).await?;
    db.run(sql!("select pg_notify({channel}, {\"hello\"})")).await?;
    let word = tokio::time::timeout(Duration::from_secs(3), news.next()).await.unwrap()?;
    assert_eq!(word, "hello");

    db.run(sql!("select pg_terminate_backend(pid) from pg_stat_activity where query = {format!(\"listen \\\"{channel}\\\"\")}")).await?;
    let lost = tokio::time::timeout(Duration::from_secs(3), news.next()).await.unwrap();
    assert!(lost.is_err());
    Ok(())
}
