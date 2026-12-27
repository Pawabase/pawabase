# ax1s-db

Postgres, MySQL and SQLite behind one clean interface. Write SQL with your values in it; they are sent apart from the text, so they cannot change it.

```sh
cargo add ax1s-db                                              # Postgres
cargo add ax1s-db --no-default-features --features sqlite      # or only SQLite
```

```rust,no_run
use ax1s_db::{Db, Result, Row, sql};

#[derive(Row)]
struct User {
    id: i64,
    name: String,
    email: Option<String>,
}

# async fn example(id: i64, email: &str) -> Result {
let db = Db::connect("postgres://localhost/shop").await?;

let user: User         = db.one(sql!("select * from users where id = {id}")).await?;          // or not_found
let user: Option<User> = db.maybe(sql!("select * from users where email = {email}")).await?;
let users: Vec<User>   = db.all(sql!("select * from users")).await?;
let count: i64         = db.value(sql!("select count(*) from users")).await?;
let names: Vec<String> = db.values(sql!("select name from users")).await?;
let changed: u64       = db.run(sql!("delete from users where id = {id}")).await?;
# Ok(()) }
```

## The address chooses the database

| Address | Feature |
| --- | --- |
| `postgres://user:password@host/name` | `postgres` (on by default) |
| `mysql://user:password@host/name` | `mysql` (version 8 or newer) |
| `sqlite:shop.db`, `sqlite::memory:` | `sqlite` |

The feature `tls`, on by default, encrypts when the address asks for it. Certificates are always checked. Postgres: `?sslmode=require`, and `&sslrootcert=ca.pem` for a certificate authority of your own.

## Writing queries

```rust
use ax1s_db::{Json, Sql, list, sql};

let (ids, tags, city) = ([1, 2, 3], vec!["new"], Some("Lagos"));

sql!("select * from users where id in ({list(ids)})");         // none matches nothing
sql!("insert into things (tags) values ({Json(&tags)})");      // any type, as JSON
sql!("select '{{}}'");                                         // braces of the SQL itself

let mut query = sql!("select * from users where true");
if let Some(city) = city {
    query += sql!(" and city = {city}");
}

let table = Sql::raw("users");                                 // never with text from someone else
sql!("select * from {table}");
```

The SQL itself is not translated: write what your database understands. MySQL has no `returning`; use `db.insert_id(…)` there.

## Rows

`#[derive(Row)]` reads by the names of the fields, and `#[derive(Insert)]` writes by them. Tuples are rows too.

| On a field | |
| --- | --- |
| `#[col(rename = "customer_name")]` | the column has another name |
| `#[col(json)]` | kept as JSON |
| `#[col(default)]` | the default when the query does not give the column |
| `#[col(skip)]` | not a column |

## Transactions

```rust,no_run
# use ax1s_db::{Db, Result, sql};
# async fn example(db: Db, from: i64, to: i64, amount: i64) -> Result {
db.transaction(async |tx| {
    tx.run(sql!("update accounts set balance = balance - {amount} where id = {from}")).await?;
    tx.run(sql!("update accounts set balance = balance + {amount} where id = {to}")).await?;
    Ok(())
})
.await?;
# Ok(()) }
```

An error undoes it, and so does dropping it halfway. `tx.part(…)` is a part that may fail without the rest, and `tx.after_commit(…)` runs something once it is saved.

## More

- `db.insert("users", &many).await?` puts many rows in a table, tens of thousands of values in one trip.
- `db.stream::<User>(sql)` gives rows one at a time, never all in memory.
- `db.lock("nightly report").await?` holds a lock that every server on the same database sees.
- `Db::options(url).connections(20).timeout("5s").log_slower_than("200ms").connect()`
- Errors mean the same everywhere: something that exists already is `conflict` with the code `unique`, a missing value is `invalid`, a database that is away is `unavailable`.
- `&dyn Executor` takes a `Db` or a `Tx`.

## Good to know

- SQLite has one writer. Inside `db.transaction`, write with `tx`; writing with `db` would wait for the transaction, which waits for you. A `with …` query uses the writer too.
- In SQLite, times are text such as `2026-02-03T04:05:06.000000Z`, which sorts by time.
- MySQL: `run` counts the rows that were found, also those that did not differ. Changing tables ends a transaction there.
- Types of Postgres that are not known here, such as `interval`, are read with `column::text`.
