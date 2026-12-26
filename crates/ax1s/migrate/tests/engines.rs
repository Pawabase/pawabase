//! Every database has to pass the same tests, each in a database of its own.

use ax1s_core::{Id, Result};
use ax1s_db::{Db, Engine, Sql};
use ax1s_migrate::{Direction, Migrations, State, migrations};
use std::{panic::AssertUnwindSafe, path::PathBuf};

const SERVERS: [(&str, &str); 2] = [
    ("AX1S_POSTGRES", "postgres://postgres@127.0.0.1:15501/ax1s"),
    ("AX1S_MYSQL", "mysql://root@127.0.0.1:15503/ax1s"),
];

/// Makes a database, uses it, and drops it, also when the test fails.
async fn on_server(server: usize, test: impl AsyncFnOnce(Db)) {
    let (key, default) = SERVERS[server];
    let url = std::env::var(key).unwrap_or(default.into());
    let admin = Db::connect(url.as_str()).await.unwrap();
    let name = format!("migrate_{}", Id::new()).to_lowercase();
    admin
        .script(&format!("create database {name}"))
        .await
        .unwrap();
    let own = format!("{}/{name}", url.rsplit_once('/').unwrap().0);
    let db = Db::options(own).connections(12).connect().await.unwrap();
    let test = futures_util::FutureExt::catch_unwind(AssertUnwindSafe(test(db))).await;
    let force = if server == 0 { " with (force)" } else { "" };
    admin
        .script(&format!("drop database {name}{force}"))
        .await
        .unwrap();
    test.unwrap_or_else(|panic| std::panic::resume_unwind(panic));
}

async fn on_file(test: impl AsyncFnOnce(Db)) {
    let folder = temporary();
    let db = Db::connect(format!("sqlite:{}", folder.join("test.db").display()))
        .await
        .unwrap();
    test(db).await;
    std::fs::remove_dir_all(folder).unwrap();
}

fn temporary() -> PathBuf {
    let folder = std::env::temp_dir().join(format!("ax1s-migrate-{}", Id::new()));
    std::fs::create_dir(&folder).unwrap();
    folder
}

macro_rules! everywhere {
    ($($test:ident)*) => {
        mod postgres { $(#[tokio::test(flavor = "multi_thread")]
            async fn $test() { super::on_server(0, super::$test).await })* }
        mod mysql { $(#[tokio::test(flavor = "multi_thread")]
            async fn $test() { super::on_server(1, super::$test).await })* }
        mod sqlite { $(#[tokio::test(flavor = "multi_thread")]
            async fn $test() { super::on_file(super::$test).await })* }
    };
}

everywhere! { up_down_and_to ten_at_once refusals failures by_hand }

async fn count(db: &Db, what: &str) -> i64 {
    db.value(Sql::raw(format!("select count(*) from {what}")))
        .await
        .unwrap()
}

async fn states(migrations: &Migrations, db: &Db) -> Vec<State> {
    migrations
        .status(db)
        .await
        .unwrap()
        .iter()
        .map(|status| status.state)
        .collect()
}

fn code<T: std::fmt::Debug>(result: Result<T>) -> String {
    result.unwrap_err().code_str().to_owned()
}

async fn up_down_and_to(db: Db) {
    use State::{Done, Waiting};
    let migrations = migrations!("tests/migrations");
    assert_eq!(states(&migrations, &db).await, [Waiting; 3]);

    let ran = migrations.up(&db).await.unwrap();
    assert_eq!(
        ran.iter().map(|change| change.number).collect::<Vec<_>>(),
        [1, 2, 3]
    );
    assert_eq!(ran[2].name.contains("mysql"), db.engine() == Engine::MySql);
    assert_eq!(
        (
            count(&db, "notes").await,
            migrations.up(&db).await.unwrap().len()
        ),
        (2, 0)
    );

    let undone = migrations.down(&db, 2).await.unwrap();
    let undone: Vec<_> = undone
        .iter()
        .map(|change| (change.number, change.direction))
        .collect();
    assert_eq!(undone, [(3, Direction::Down), (2, Direction::Down)]);
    assert_eq!(count(&db, "notes").await, 0);
    assert_eq!(states(&migrations, &db).await, [Done, Waiting, Waiting]);

    assert_eq!(migrations.to(&db, 2).await.unwrap().len(), 1);
    assert_eq!(migrations.to(&db, 0).await.unwrap().len(), 2);
    assert_eq!(code(migrations.to(&db, 9).await), "not_found");
    assert_eq!(migrations.down(&db, 5).await.unwrap().len(), 0);

    let status = migrations.status(&db).await.unwrap();
    assert_eq!(status[0].to_string(), "0001_notes.sql  waiting");
}

async fn ten_at_once(db: Db) {
    // Also shows that this can be spawned.
    let servers: Vec<_> = (0..10)
        .map(|_| {
            let db = db.clone();
            tokio::spawn(async move { migrations!("tests/migrations").up(&db).await })
        })
        .collect();
    let mut ran = 0;
    for server in servers {
        ran += server.await.unwrap().unwrap().len();
    }
    assert_eq!((ran, count(&db, "notes").await), (3, 2));
}

const ONE: (&str, &str) = (
    "1_one.sql",
    "create table one (x int);\n-- down\ndrop table one",
);
const TWO: (&str, &str) = ("2_two.sql", "create table two (x int);");
const THREE: (&str, &str) = ("3_three.sql", "create table three (x int);");

async fn refusals(db: Db) {
    let first = Migrations::new([ONE, THREE]);
    first.up(&db).await.unwrap();

    // Another way back, and other line ends, are no change. Another way there is.
    let fine = Migrations::new([(ONE.0, "create table one (x int);\r\n-- down\r\n"), THREE]);
    assert!(fine.up(&db).await.unwrap().is_empty());
    let changed = Migrations::new([(ONE.0, "create table one (y int);"), THREE]);
    let error = changed.up(&db).await.unwrap_err();
    assert_eq!(error.code_str(), "migration_changed");
    assert!(
        error
            .message()
            .starts_with("1_one.sql: changed after it ran"),
        "{error}"
    );
    assert_eq!(states(&changed, &db).await, [State::Changed, State::Done]);

    // One that is gone, unless it came from a newer program.
    let gone = Migrations::new([THREE]);
    assert_eq!(code(gone.up(&db).await), "migration_missing");
    assert_eq!(states(&gone, &db).await, [State::Missing, State::Done]);
    assert!(gone.allow_missing().up(&db).await.is_ok());
    assert!(Migrations::new([ONE]).up(&db).await.is_ok());

    // One that comes late.
    let late = Migrations::new([ONE, TWO, THREE]);
    assert_eq!(code(late.up(&db).await), "migration_late");
    assert_eq!(late.any_order().up(&db).await.unwrap().len(), 1);

    // No way back: nothing at all is undone.
    let error = Migrations::new([ONE, TWO, THREE])
        .down(&db, 3)
        .await
        .unwrap_err();
    assert!(
        error
            .message()
            .contains("3_three.sql has no `-- down` part"),
        "{error}"
    );
    assert_eq!(count(&db, "one").await + count(&db, "three").await, 0);

    for files in [
        [("1_a.sql", "begin; select 1; commit;"), TWO],
        [("1_a.sql", "select 'x"), TWO],
        [("2_a.sql", "select 1"), TWO],
        [("a.sql", "select 1"), TWO],
    ] {
        assert_eq!(
            code(Migrations::new(files).table("other").up(&db).await),
            "invalid"
        );
    }
    assert_eq!(
        code(Migrations::new([ONE]).table("a; b").up(&db).await),
        "invalid"
    );
}

async fn failures(db: Db) {
    let bad = |text: &'static str| Migrations::new([ONE, (TWO.0, text)]);
    let half = bad(
        "create table two (x int);\ninsert into two values (1);\ninsert into nowhere values (1);",
    );
    let error = half.up(&db).await.unwrap_err();
    assert!(
        error.message().starts_with("2_two.sql, line 3: "),
        "{error}"
    );
    assert!(error.message().contains("nowhere"), "{error}");
    assert_eq!(count(&db, "one").await, 0);
    let good = bad("create table two (x int);");
    if db.engine() == Engine::MySql {
        // The table is there, so nothing goes on until someone looked at it.
        assert_eq!(states(&half, &db).await, [State::Done, State::Unfinished]);
        assert_eq!(code(good.up(&db).await), "migration_unfinished");
        assert_eq!(code(good.down(&db, 1).await), "migration_unfinished");
        db.script("drop table two").await.unwrap();
        good.mark_not_run(&db, 2).await.unwrap();
    } else {
        assert_eq!(states(&half, &db).await, [State::Done, State::Waiting]);
    }

    // Where only rows were changed, every database can take it back.
    let rows = bad("insert into one values (1); insert into nowhere values (1);");
    assert_eq!(code(rows.up(&db).await), "migration_failed");
    assert_eq!(count(&db, "one").await, 0);
    assert_eq!(good.up(&db).await.unwrap().len(), 1);
}

async fn by_hand(db: Db) {
    // Without a transaction, a failure is remembered in every database.
    let text = "-- no transaction\ncreate table two (x int);\ninsert into nowhere values (1);";
    let files = Migrations::new([ONE, (TWO.0, text)]).table("steps");
    assert_eq!(code(files.up(&db).await), "migration_failed");
    assert_eq!(count(&db, "two").await, 0);
    assert_eq!(code(files.up(&db).await), "migration_unfinished");
    files.mark_done(&db, 2).await.unwrap();
    assert_eq!(states(&files, &db).await, [State::Done, State::Done]);
    assert_eq!(code(files.mark_done(&db, 7).await), "not_found");

    // What can only run without one.
    let special = match db.engine() {
        Engine::Postgres => {
            "-- no transaction\ncreate index concurrently a on one (x);\n\
             create index concurrently b on one (x);\n-- down\ndrop index concurrently a; drop index concurrently b"
        }
        Engine::MySql => {
            "create trigger t before insert on one for each row begin\n\
             if new.x is null then set new.x = 5; end if; end;\n\
             insert into one values (null);\n-- down\ndrop trigger t;"
        }
        _ => {
            "-- no transaction\npragma foreign_keys = off;\nbegin;\n\
             create trigger t after insert on one begin update one set x = 5; end;\n\
             insert into one values (null);\ncommit;\n-- down\ndrop trigger t;"
        }
    };
    let special = Migrations::new([(THREE.0, special)]).table("special");
    special.up(&db).await.unwrap();
    if db.engine() != Engine::Postgres {
        assert_eq!(count(&db, "one where x = 5").await, 1);
    }
    if db.engine() == Engine::Sqlite {
        assert_eq!(
            count(&db, "pragma_foreign_keys where foreign_keys = 1").await,
            1
        );
    }
    special.down(&db, 1).await.unwrap();
}

#[test]
fn a_folder_is_read_while_the_program_runs() {
    let folder = temporary();
    assert!(Migrations::folder(folder.join("nowhere")).is_err());
    std::fs::write(folder.join("0001_a.sql"), "select 1").unwrap();
    std::fs::write(folder.join("notes.txt"), "x").unwrap();
    assert!(Migrations::folder(&folder).is_ok());
    std::fs::write(folder.join("b.sql"), "select 1").unwrap();
    assert!(
        Migrations::folder(&folder)
            .unwrap_err()
            .message()
            .contains("b.sql")
    );
    std::fs::remove_dir_all(folder).unwrap();
}
