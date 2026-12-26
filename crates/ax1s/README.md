# AX1S

Small, fast Rust packages for building servers. Install the one you need, or all of them.

> **Status: design.** This page shows how AX1S will look and feel. None of it is built yet, and names may change.

```rust
use ax1s_http::{App, Path, Result};

#[tokio::main]
async fn main() -> Result {
    App::new()
        .get("/", async || "Hello")
        .get("/hello/{name}", async |Path(name): Path<String>| format!("Hello, {name}"))
        .listen("127.0.0.1:3000")
        .await
}
```

## Packages

| Package | What it does |
| --- | --- |
| [`ax1s-core`](#core) | Errors, ids, durations |
| [`ax1s-http`](#http) | Server, routes, requests and responses |
| [`ax1s-middleware`](#middleware) | CORS, compression, limits, timeouts, logging |
| [`ax1s-validate`](#validate) | Checks input and says what is wrong |
| [`ax1s-db`](#db) | Postgres: queries, rows, transactions |
| [`ax1s-migrate`](#migrate) | Changes to the database, in order |
| [`ax1s-queue`](#queue) | Background jobs, with retries and delays |
| [`ax1s-scheduler`](#scheduler) | Cron and intervals, with time zones |
| [`ax1s-cache`](#cache) | A cache in memory, with expiry |
| [`ax1s-dns`](#dns) | DNS lookups, and a DNS server |

Four things are true of all of them:

- **Each works alone.** Use `ax1s-queue` in an Axum app, or `ax1s-dns` in a command-line tool.
- **You choose what is behind it.** Memory while you develop, Postgres when you deploy, or your own.
- **`?` works everywhere.** Any error becomes an `ax1s` error, with nothing to convert.
- **Times are written the way you say them:** `"30s"`, `"5m"`, `"1h30m"`.

---

## Core

```sh
cargo add ax1s-core
```

### Errors

```rust
use ax1s_core::{Error, Result, OrError};

fn withdraw(account: Option<Account>, amount: u64) -> Result<Account> {
    let account = account.or_not_found("There is no such account.")?;

    if amount > account.balance {
        return Err(Error::conflict("There is not enough money.").code("too_little_money"));
    }

    Ok(account.minus(amount))
}
```

Every kind has its own status: `invalid`, `unauthorized`, `forbidden`, `not_found`, `conflict`, `too_large`, `too_many`, `timeout`, `unavailable`, `internal`.

An error from another library becomes `internal`. The cause goes to your logs and never to the person who asked.

### Ids and durations

```rust
use ax1s_core::{Id, duration};

let id = Id::new();                       // 01KDDS7Q4M8Z… newer ids sort last
let wait = duration::parse("1h30m")?;     // for text that comes from someone else
```

---

## HTTP

```sh
cargo add ax1s-http
```

### Routes

```rust
App::new()
    .get("/users", list_users)
    .post("/users", create_user)
    .get("/users/{id}", show_user)
    .delete("/users/{id}", delete_user)
    .get("/files/{*path}", read_file)     // everything after /files/
```

Keep each part of an app in its own file, and put them together:

```rust
// users.rs
pub fn routes() -> Routes {
    Routes::new()
        .get("/", list)
        .post("/", create)
        .get("/{id}", show)
}

// main.rs
App::new()
    .at("/users", users::routes())
    .at("/admin", admin::routes().wrap(admins_only))
```

### Reading a request

Say what you need as arguments. It is read and checked before your code runs.

```rust
async fn show(Path(id): Path<u64>) -> Result<Json<User>> { … }

async fn post(Path((user, post)): Path<(u64, String)>) -> Result<Json<Post>> { … }

async fn search(Query(find): Query<Find>) -> Result<Json<Vec<User>>> { … }

async fn create(Json(new): Json<NewUser>) -> Result<Json<User>> { … }

async fn sign_in(Form(login): Form<Login>) -> Result<Redirect> { … }

async fn upload(body: Body) -> Result<String> { … }             // a stream
```

### Sharing a database, or anything else

```rust
App::new()
    .with(db)
    .with(mailer)
    .get("/users", list)

async fn list(Use(db): Use<Db>) -> Result<Json<Vec<User>>> {
    Ok(Json(db.all(sql!("select * from users")).await?))
}
```

Forget a `.with(…)`, and the app says so when it starts, not when someone calls it:

```text
GET /users needs a Db, and the app was not given one. Add .with(db).
```

### Answering

Return what you have:

```rust
async || "text"
async || Json(user)
async || Html("<h1>Hello</h1>")
async || (Status::CREATED, Json(user))
async || Redirect::to("/login")
async || Status::NO_CONTENT
```

An error answers with its status and a clear body:

```json
{ "error": "too_little_money", "message": "There is not enough money." }
```

### Live updates

```rust
async fn prices(Use(feed): Use<Feed>) -> Sse {
    Sse::new(feed.stream().map(|price| Event::json(&price)))
        .keep_alive("15s")
}
```

### Settings

```rust
App::new()
    .max_body("5mb")
    .drain("30s")                        // time to finish open requests when it stops
    .fallback(async || (Status::NOT_FOUND, "Nothing here"))
    .listen("0.0.0.0:3000")
    .await
```

### Testing

No port, no network:

```rust
#[tokio::test]
async fn a_user_can_be_made() {
    let app = app().test();

    let reply = app.post("/users").json(&json!({ "name": "Ada" })).await;

    assert_eq!(reply.status(), 201);
    assert_eq!(reply.json::<User>().name, "Ada");
}
```

---

## Middleware

```sh
cargo add ax1s-middleware
```

```rust
App::new()
    .wrap(RequestId::new())
    .wrap(Log::new())
    .wrap(Cors::new().origin("https://example.com").credentials())
    .wrap(Compress::new())
    .wrap(Secure::new())
    .wrap(Timeout::new("10s"))
    .wrap(Limit::per_minute(100))
```

The first one is the outermost: it sees the request first and the answer last.

Limit by anything:

```rust
Limit::per_minute(10).by(|req| req.header("x-api-key"))
Limit::new(5, "15m")                      // five in fifteen minutes
```

Your own is a function:

```rust
async fn admins_only(req: Request, next: Next) -> Result<Response> {
    let user = current_user(&req).or_unauthorized("Sign in first.")?;

    if !user.admin {
        return Err(Error::forbidden("Only admins can do this."));
    }

    Ok(next.run(req).await)
}
```

---

## Validate

```sh
cargo add ax1s-validate
```

```rust
#[derive(Deserialize, Validate)]
struct NewUser {
    #[check(len(2..=50))]
    name: String,

    #[check(email)]
    email: String,

    #[check(range(18..=120))]
    age: u8,

    #[check(url)]                         // checked only when it is there
    website: Option<String>,

    #[check(nested)]
    address: Address,

    #[check(len(1..=5), each(nested))]
    phones: Vec<Phone>,

    #[check(with(not_taken_word))]        // your own function
    username: String,
}
```

Anywhere:

```rust
user.validate()?;
```

In a route, `Valid` reads the JSON and checks it:

```rust
async fn create(Valid(user): Valid<NewUser>) -> Result<Json<User>> { … }
```

Everything that is wrong comes back at once:

```json
{
  "error": "invalid",
  "message": "Some fields are not right.",
  "details": {
    "email": ["This is not an email address."],
    "address.city": ["This is required."]
  }
}
```

---

## DB

```sh
cargo add ax1s-db
```

### Queries

Write SQL with your values in it. They are sent to Postgres apart from the text, so they cannot change the query.

```rust
use ax1s_db::{Db, Row, sql};

#[derive(Row)]
struct User {
    id: i64,
    name: String,
    email: Option<String>,
}

let db = Db::connect("postgres://localhost/shop").await?;

let users: Vec<User>   = db.all(sql!("select * from users where age > {min}")).await?;
let user: User         = db.one(sql!("select * from users where id = {id}")).await?;      // or not_found
let user: Option<User> = db.maybe(sql!("select * from users where email = {email}")).await?;
let count: i64         = db.value(sql!("select count(*) from users")).await?;
let changed: u64       = db.run(sql!("update users set name = {name} where id = {id}")).await?;
```

### Queries in pieces

```rust
let mut query = sql!("select * from users where true");

if let Some(city) = city {
    query += sql!(" and city = {city}");
}

query += sql!(" order by id desc limit {limit}");
```

### Transactions

Saved when it ends well, undone when it does not:

```rust
db.transaction(async |tx| {
    tx.run(sql!("update accounts set balance = balance - {amount} where id = {from}")).await?;
    tx.run(sql!("update accounts set balance = balance + {amount} where id = {to}")).await?;
    Ok(())
})
.await?;
```

### Many rows

```rust
db.insert("users", &new_users).await?;               // one trip, however many

let mut rows = db.stream::<User>(sql!("select * from users"));
while let Some(user) = rows.next().await { … }       // never all in memory
```

### Settings

```rust
Db::options("postgres://localhost/shop")
    .connections(20)
    .timeout("5s")
    .log_slower_than("200ms")
    .connect()
    .await?
```

---

## Migrate

```sh
cargo add ax1s-migrate
```

One file for each change:

```text
migrations/
  0001_users.sql
  0002_orders.sql
```

```sql
create table users (
    id   bigint generated always as identity primary key,
    name text not null
);

-- down
drop table users;
```

They are built into your program, so there is nothing to copy to the server:

```rust
use ax1s_migrate::migrations;

migrations!("migrations").up(&db).await?;
```

```rust
let migrations = migrations!("migrations");

migrations.status(&db).await?;            // what ran, and what has not
migrations.down(&db, 1).await?;           // undo the last one
```

- Each runs in a transaction, so a failure leaves nothing half done.
- Several servers can start at once: one runs them, the others wait.
- A file that was changed after it ran is refused, with its name.

---

## Queue

```sh
cargo add ax1s-queue
```

A job is a struct:

```rust
#[derive(Serialize, Deserialize, Job)]
struct WelcomeEmail {
    to: String,
}
```

Put it in the queue:

```rust
let queue = Queue::memory();

queue.push(WelcomeEmail { to }).await?;

queue.push(WelcomeEmail { to })
    .delay("10m")
    .retries(5)
    .unique("welcome:42")                 // once, however often it is pushed
    .urgent()
    .await?;
```

Run them:

```rust
Worker::new(queue)
    .on(send_welcome)
    .on(resize_picture)
    .concurrency(50)
    .timeout("30s")
    .run()
    .await

async fn send_welcome(job: Task<WelcomeEmail>) -> Result {
    mailer.send(&job.to).await?;          // an error tries again later, waiting longer each time
    Ok(())
}
```

What failed every time is kept, to look at and run again:

```rust
for job in queue.failed().await? {
    println!("{} {}", job.name, job.error);
    queue.replay(&job.id).await?;
}
```

Keep jobs in Postgres, so they outlive the program and many servers can share them:

```rust
let queue = Queue::postgres(&db).await?;
```

A job whose server dies is run again by another. So a job can run twice, and should be safe to.

### Together with your data

The job is there only if the order is:

```rust
db.transaction(async |tx| {
    tx.run(sql!("insert into orders (id) values ({id})")).await?;
    queue.push(SendReceipt { id }).within(&tx).await?;
    Ok(())
})
.await?;
```

---

## Scheduler

```sh
cargo add ax1s-scheduler
```

```rust
Scheduler::new()
    .zone("Africa/Lagos")
    .every("30s", "heartbeat", beat)
    .cron("0 9 * * mon-fri", "daily report", send_report)
    .run()
    .await?;
```

- A run that is still going is never started a second time.
- A wrong cron expression or zone is an error at the start, not a job that never runs.

From elsewhere in your program:

```rust
let scheduler = scheduler.start()?;

scheduler.trigger("daily report");
scheduler.pause("heartbeat");
scheduler.next("daily report");           // when it runs next
scheduler.stop().await;                   // lets what runs finish
```

With several servers, only one runs each time:

```rust
Scheduler::new().once_across(&db)
```

---

## Cache

```sh
cargo add ax1s-cache
```

```rust
let cache = Cache::new(10_000).ttl("5m");

cache.set("user:42", user);
cache.get("user:42");                     // Option<User>
cache.remove("user:42");
```

Load what is missing. A hundred requests at once load it one time:

```rust
let user = cache
    .get_or("user:42", async || db.one(sql!("select * from users where id = 42")).await)
    .await?;
```

```rust
cache.set_for("code:42", code, "30s");    // a time of its own
cache.stats();                            // hits, misses, size
```

When it is full, it lets go of what was not used lately.

---

## DNS

```sh
cargo add ax1s-dns
```

### Lookups

```rust
let dns = Dns::system()?;                 // or Dns::new(["1.1.1.1", "8.8.8.8"])

dns.ip("example.com").await?;             // Vec<IpAddr>
dns.mx("example.com").await?;             // mail servers, the first choice first
dns.txt("example.com").await?;
dns.cname("www.example.com").await?;
dns.caa("example.com").await?;
```

Check that someone owns a domain:

```rust
if dns.has_txt("_verify.example.com", &token).await? {
    domain.confirm().await?;
}
```

### Your own server

```rust
let zone = Zone::new("example.com")
    .ttl("5m")
    .a("@", [203, 0, 113, 10])
    .cname("www", "example.com")
    .mx("@", 10, "mail.example.com")
    .txt("@", "v=spf1 -all")
    .a("*", [203, 0, 113, 11]);           // any other name

Server::new()
    .zone(zone)
    .listen("0.0.0.0:53")                 // UDP and TCP
    .await?;
```

Or answer from anywhere, such as a database:

```rust
Server::new()
    .answer(async |ask: Question| find_records(&ask.name, ask.kind).await)
    .listen("0.0.0.0:53")
    .await?;
```

---

## All together

```rust
#[tokio::main]
async fn main() -> Result {
    let db = Db::connect(&env::var("DATABASE_URL")?).await?;
    migrations!("migrations").up(&db).await?;

    let queue = Queue::postgres(&db).await?;
    let worker = Worker::new(queue.clone()).on(send_welcome);
    let clock = Scheduler::new().every("1h", "clean up", clean_up);

    let app = App::new()
        .wrap(Log::new())
        .wrap(Limit::per_minute(100))
        .with(db)
        .with(queue)
        .post("/users", create_user);

    tokio::try_join!(app.listen("0.0.0.0:3000"), worker.run(), clock.run())?;
    Ok(())
}

async fn create_user(
    Use(db): Use<Db>,
    Use(queue): Use<Queue>,
    Valid(new): Valid<NewUser>,
) -> Result<(Status, Json<User>)> {
    let user: User = db
        .one(sql!("insert into users (name, email) values ({new.name}, {new.email}) returning *"))
        .await?;

    queue.push(WelcomeEmail { to: new.email }).await?;

    Ok((Status::CREATED, Json(user)))
}
```

## Next

`storage`, `mail`, `token`, `password`, `session`, `otp`, `passkey`, `oauth`, `websocket`, `pubsub`, `webhook`, `client`, `policy`, `crypto`, `openapi`, `trace`, `config`, `cli`, and more.
