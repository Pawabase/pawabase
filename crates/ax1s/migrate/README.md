# ax1s-migrate

Changes to the database, built into your program and run in order. For Postgres, MySQL and SQLite,
through `ax1s-db`.

```sh
cargo add ax1s-migrate ax1s-db
```

One file for each change, in a folder beside your `Cargo.toml`:

```text
migrations/
  0001_users.sql
  0002_orders.sql
```

```sql
create table users (
    id   bigint primary key,
    name varchar(100) not null
);

-- down
drop table users;
```

They are built into your program, so there is nothing to copy to the server:

```rust,ignore
use ax1s_migrate::migrations;

let migrations = migrations!("migrations");

migrations.up(&db).await?;               // run what has not run yet
migrations.status(&db).await?;           // what ran, and what has not
migrations.down(&db, 1).await?;          // undo the last one
migrations.to(&db, 2).await?;            // up or down until 2 is the last
```

- Several servers can start at once: one runs them, the others wait.
- A file that was changed after it ran is refused, with its name. The `-- down` part may change.
- Two files with one number, or a wrong name, do not compile.

Cargo builds again when a file changes. For it to see a **new** file, add a `build.rs`:

```rust,no_run
fn main() {
    println!("cargo::rerun-if-changed=migrations");
}
```

## Files

The number decides the order: `0001`, or a time such as `20261227103000`.

For one engine, name it. That file is then used in place of the common one, which may also not exist:

```text
0003_index.sql
0003_index.mysql.sql        also .postgres.sql and .sqlite.sql
```

Quotes, comments, dollar quotes and the bodies of triggers and functions may contain `;`. In MySQL
files you can also write `delimiter //`, which you need for a body without `begin ... end`.

Files from somewhere else:

```rust,no_run
# fn example() -> ax1s_core::Result {
use ax1s_migrate::Migrations;

let from_disk = Migrations::folder("/etc/shop/migrations")?;
let from_code = Migrations::new([("0001_users.sql", "create table users (id bigint primary key)")]);
# Ok(())
# }
```

## Settings

| | |
|---|---|
| `.table("shop_migrations")` | the table that remembers what ran, instead of `_migrations` |
| `.allow_missing()` | a file that ran may be gone |
| `.any_order()` | also run a file with a lower number than one that ran, as after joining two branches |

Files that ran with a higher number than yours are only a warning: a newer version of your program
was here, and you went back to an older one.

## When a file fails

**Postgres and SQLite** run each file in a transaction, so nothing of it is left. For what cannot be in
one, such as `create index concurrently` or `pragma foreign_keys = off`, write `-- no transaction`
at the top.

**MySQL** saves each `create`, `alter` and `drop` at once, and nobody can undo that. If a file fails
after such a statement, it counts as not finished. The same is true for `-- no transaction`. Nothing
more runs until you looked at the database, put it right and said so:

```rust,no_run
# async fn example(migrations: ax1s_migrate::Migrations, db: ax1s_db::Db) -> ax1s_core::Result {
migrations.mark_done(&db, 3).await?;         // all of it is there now
migrations.mark_not_run(&db, 3).await?;      // none of it is there: run it again
# Ok(())
# }
```

One such statement in each file saves you from this. `mark_done` is also how to begin with a database
that has the tables already.

## Limits

- It needs two connections at once, except in SQLite: one holds the lock.
- With `-- no transaction` in Postgres, each statement may be on a connection of its own, so a `set`
  does not last until the next one.
- A setting that a MySQL file changes, such as `set foreign_key_checks = 0`, stays on that
  connection. Change it back at the end of the file.
- It reads SQL, not the commands of `psql`, such as `\i` and `copy ... from stdin`.
