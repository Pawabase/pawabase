# AX1S

Small, fast Rust packages for building servers. Install the one you need, or all of them.

```rust
use ax1s_http::{Axis, Result, get, options};

#[get("/hello/{name}")]
async fn hello(name: String) -> String {
    format!("Hello, {name}")
}

#[tokio::main]
async fn main() -> Result {
    Axis::new(options! { routes: [hello] }).listen("127.0.0.1:3000").await
}
```

## Packages

| Package | What it does |
| --- | --- |
| [`ax1s-core`](#core) | Errors, ids, durations |
| [`ax1s-http`](#http) | Server, routes, requests and responses |
| [`ax1s-realtime`](#realtime) | WebSockets as routes, with topics, history and who is there |
| [`ax1s-auth`](#auth) | Passwords, sessions, codes, passkeys, tokens, API keys, sign-in with others |
| [`ax1s-image`](#image) | Opens uploaded pictures, changes them and writes them small |
| [`ax1s-storage`](#storage) | Files in S3 and everything like it, in a folder or in memory, with links and uploads |
| [`ax1s-middleware`](#middleware) | CORS, compression, limits, timeouts, logging |
| [`ax1s-validate`](#validate) | Checks input and says what is wrong |
| [`ax1s-db`](#db) | Postgres, MySQL and SQLite: queries, rows, transactions |
| [`ax1s-migrate`](#migrate) | Changes to the database, in order |
| [`ax1s-queue`](#queue) | Background jobs, with retries and delays, in memory, Redis or a database |
| [`ax1s-scheduler`](#scheduler) | Cron and intervals, with time zones, on one server or many |
| [`ax1s-cache`](#cache) | A cache in memory, Redis or a database |
| [`ax1s-dns`](#dns) | DNS lookups, and a DNS server |

Four things are true of all of them:

- **Each works alone.** Use `ax1s-queue` in an Axum app, or `ax1s-dns` in a command-line tool.
- **You choose what is behind it.** Memory while you develop; Redis, Postgres, MySQL or SQLite when you deploy; or your own.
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

A route is a function. Say what you need as arguments, and return what you have:

```rust
#[get("/users/{id}")]
async fn show(id: i64, db: Db) -> Result<User> {
    db.one(sql!("select * from users where id = {id}")).await
}

#[get("/users")]                                    // /users?page=2
async fn list(page: Option<i64>, db: Db) -> Result<Vec<User>> { … }

#[post("/users", status = 201)]
async fn create(new: NewUser, db: Db) -> Result<User> { … }

#[delete("/users/{id}")]
async fn remove(id: i64, db: Db) -> Result { … }    // 204
```

What an argument is decides where it comes from:

| | |
| --- | --- |
| its name is in the path | from there |
| a number, text, `Id`, … | after the `?` |
| a struct with `#[derive(Input)]` | the body, as JSON, and checked |
| `Body`, `Form<T>`, `HeaderMap`, … | what it says |
| anything else, such as a `Db` | what the app shares |

```rust
#[derive(Input)]
struct NewUser {
    #[check(len(2..=50))]
    name: String,

    #[check(email)]
    email: String,
}
```

And what you return becomes the answer: text is text, a struct or a list is JSON, nothing is a 204, and `None` is a 404. An error answers with its status and a clear body:

```json
{ "error": "too_little_money", "message": "There is not enough money." }
```

### The app

```rust
Axis::new(options! {
    routes: [home, get("/health", async || "fine")],
    groups: {
        "/users": users::routes(),
        "/admin": admin::routes().wrap(admins_only),
    },
    share: [db, mailer],
    wrap: [Log::new(), Limit::per_minute(100)],
    max_body: "5mb",
    drain: "30s",                                   // time to finish open requests when it stops
})
.listen("0.0.0.0:3000")
.await
```

Keep each part of an app in its own file:

```rust
// users.rs
pub fn routes() -> Routes {
    routes![list, create, show, remove]
}
```

A misspelled option does not compile, and neither does `{id}` without an argument `id`. Forget to share something, and the app says so when it starts, not when someone calls it:

```text
GET /users needs a Db, and the app does not have one. Add it to `share`.
```

### Live updates

```rust
#[get("/prices")]
async fn prices(feed: Feed) -> Sse {
    Sse::new(feed.stream().map(|price| Event::json(&price)))
        .keep_alive("15s")
}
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

## Realtime

```sh
cargo add ax1s-realtime
```

A WebSocket is a route, with the same arguments as any other:

```rust
#[ws("/robots/{id}")]
async fn robot(id: u32, mut socket: Socket, db: Db) -> Result {
    while let Some(says) = socket.read::<Says>().await? {
        socket.json(&answer(&db, id, says).await?).await?;
    }
    Ok(())
}
```

Add topics when you want them:

```rust
#[ws("/chat/{room}")]
async fn chat(room: String, mut socket: Socket, live: Live) -> Result {
    socket.subscribe(&live, &room).await?;

    while let Some(text) = socket.read::<String>().await? {
        live.publish(&room, &text).await?;
    }
    Ok(())
}
```

Publish from anywhere, and on any server:

```rust
let live = Live::memory();
let live = Live::redis("redis://localhost").await?;       // feature `redis`

live.publish("orders:42", &order).await?;
live.members("room:1").await?;                            // who is there
```

Or let the page choose its topics, with a small client that connects again by itself and gets what it missed:

```js
const live = new Realtime("/live")
live.subscribe("orders:42", (order) => show(order))
```

---

## Auth

```sh
cargo add ax1s-auth --features postgres,oauth
```

```rust
let auth = Auth::new(settings! {
    key: Key::env("APP_KEY")?,
    store: Store::db(&db).await?,                   // or Redis, or memory
    url: "https://example.com",
    providers: [Provider::google(id, secret)],
})?;

#[get("/me")]
async fn me(who: Who) -> String {                   // 401 without one
    who.id().into()
}

#[post("/sign-in")]
async fn sign_in(form: Credentials, visit: Visit, auth: Auth, db: Db) -> Result<SignedIn> {
    let guess = auth.guess(&form.email, &visit).await?;
    let found: Option<User> = db.maybe(…).await?;
    let (user, _) = auth.passwords.of(found, |user| &user.password, &form.password).await?;
    guess.right().await?;
    auth.sign_in(user.id, Proof::Password, &visit).grants(["posts:*"]).await
}
```

Also in it: codes and links, authenticator apps and recovery codes, passkeys, signed and refresh tokens, API keys, signed messages between servers, signing in a TV with a phone, and roles. Each part works without the others and without `ax1s-http`. See [its README](crates/auth/README.md).

---

## Image

```sh
cargo add ax1s-image
```

```rust
let small = Image::open(&upload)?.cover(400, 300, Focus::Smart).webp(80)?;
```

Photos stand upright, their colors are right, and where they were taken is gone. A file that lies about its size, or is broken, is an error and never a crash.

The same as a route, with every picture made once:

```rust
#[get("/photos/{name}")]
async fn photo(name: String, change: Change, images: Images) -> Result<Made> {
    images.get(&name, &change, async || files.read(&name).await).await
}
```

```html
<img src="/photos/cat?w=400&h=300&fit=cover&focus=smart&f=auto">
```

Also in it: rounding, blurring, sharpening, logos, moving GIFs, a file under a given size, and a blurry preview while a picture loads. See [its README](crates/image/README.md).

---

## Storage

```sh
cargo add ax1s-storage
```

```rust
let files = Storage::s3(S3::aws("my-files", "eu-west-1"))?; // or S3::r2(…), or Storage::local("./files")?

files.put("photos/cat.jpg", bytes).cache("365d").only_new().await?;
let bytes = files.get("photos/cat.jpg").await?;
let link = files.link("photos/cat.jpg", "1h").await?;

let project = files.within("projects/42")?;                 // and nothing outside of it
```

A route that answers with a file, also with the part of a film that a player wants:

```rust
#[get("/files/{*name}")]
async fn file(name: String, want: Want, files: Storage) -> Result<Served> {
    files.serve(name, &want).await
}
```

Also in it: streams of any size, sent in parts; lists with folders; copies; and uploads that go from the browser straight to the storage. When S3 fails or stops halfway, it is asked again where that is safe. See [its README](crates/storage/README.md).

---

## Middleware

```sh
cargo add ax1s-middleware
```

```rust
Axis::new(options! {
    routes: [home],
    wrap: [
        RequestId::new(),
        Log::new(),
        Cors::new().origin("https://example.com").credentials(),
        Compress::new(),
        Secure::new(),
        Timeout::new("10s"),
        Limit::per_minute(100),
    ],
})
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
    let user = current_user(&req).await.or_unauthorized("Sign in first.")?;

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

In a route of `ax1s-http`, `#[derive(Input)]` does all of this before your code runs, and needs no other package:

```rust
#[post("/users")]
async fn create(new: NewUser) -> Result<User> { … }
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
cargo add ax1s-db                       # Postgres
cargo add ax1s-db --features mysql,sqlite
```

The address chooses the database: `postgres://…`, `mysql://…`, `sqlite:shop.db` or `sqlite::memory:`. Everything below is the same for all three.

### Queries

Write SQL with your values in it. They are sent apart from the text, so they cannot change the query.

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
db.insert("users", &new_users).await?;               // #[derive(Insert)] on the struct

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
  0003_index.postgres.sql               only for this database
  0003_index.sql                        for the others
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

- Each runs in a transaction, so a failure leaves nothing half done. (MySQL saves changes to tables at once: there a file that failed halfway is named, and refused until you say it is right.)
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

Keep them where they outlive the program, and where many servers can share them:

```rust
let queue = Queue::redis("redis://localhost").await?;     // feature `redis`
let queue = Queue::db(&db).await?;                        // features `postgres`, `mysql`, `sqlite`
let queue = Queue::new(my_store);                         // or a store of your own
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
Scheduler::new().once_across(&db)       // Postgres, MySQL or SQLite; or Redis
```

---

## Cache

```sh
cargo add ax1s-cache
```

```rust
let cache = Cache::memory(10_000).ttl("5m");
let cache = Cache::redis("redis://localhost").await?.ttl("5m");      // feature `redis`
let cache = Cache::db(&db).await?.ttl("5m");                         // `postgres`, `mysql`, `sqlite`

cache.set("user:42", &user).await?;
let user: Option<User> = cache.get("user:42").await?;
cache.remove("user:42").await?;
```

Load what is missing. A hundred requests at once load it one time:

```rust
let user: User = cache
    .get_or("user:42", async || db.one(sql!("select * from users where id = 42")).await)
    .await?;
```

```rust
cache.set_for("code:42", code, "30s").await?;     // a time of its own
cache.tag("team:7").set("user:42", &user).await?; // and later: cache.remove_tag("team:7")
cache.near(1_000, "5s")                           // a small copy in memory, in front of Redis
```

The fastest of all is `Memory`: typed, in this program only, and without `.await`:

```rust
let users = Memory::new(10_000).ttl("5m");
users.set(42, user);
users.get(&42);                                   // Option<User>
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

[`examples/shop`](examples/shop/src/main.rs) uses every package in one small program, on any of the three databases:

```sh
cargo run -p shop                                             # SQLite
DATABASE_URL=postgres://localhost/shop cargo run -p shop      # or mysql://…
```

```rust
#[tokio::main]
async fn main() -> Result {
    let db = Db::connect(env::var("DATABASE_URL")?).await?;
    migrations!("migrations").up(&db).await?;

    let queue = Queue::db(&db).await?;
    let worker = Worker::new(queue.clone()).with(db.clone()).on(welcome);
    let clock = Scheduler::new().once_across(&db).every("1h", "clean up", clean_up);

    let app = Axis::new(options! {
        groups: { "/users": users::routes() },
        share: [db, queue],
        wrap: [Log::new(), Limit::per_minute(100)],
    });

    tokio::try_join!(app.listen("0.0.0.0:3000"), worker.run(), clock.run())?;
    Ok(())
}
```

## Work on it

```sh
docker run -d -p 127.0.0.1:15501:5432 -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=ax1s postgres:17-alpine
docker run -d -p 127.0.0.1:15502:6379 redis:7-alpine
docker run -d -p 127.0.0.1:15503:3306 -e MYSQL_ALLOW_EMPTY_PASSWORD=yes -e MYSQL_DATABASE=ax1s mysql:8.4
cargo test --workspace --all-features
```

`AX1S_POSTGRES`, `AX1S_REDIS` and `AX1S_MYSQL` name other servers. `compare/run.sh` measures `ax1s-http` beside Axum.

## Next

`mail`, `token`, `password`, `session`, `otp`, `passkey`, `oauth`, `webhook`, `client`, `policy`, `crypto`, `openapi`, `trace`, `config`, `cli`, and more.
