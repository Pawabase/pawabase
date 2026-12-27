# AX1S: build plan and handoff

State on 2026-12-27: **all ten packages are built**, and `examples/shop` uses them together. The owner added MySQL and SQLite to `db`, and Redis and databases behind `cache`, `queue` and
`scheduler`. What follows is the plan it was built from; where it differs, the code and `README.md` are right. Next: "After the ten".

## What it is

Small Rust packages for building servers, in the spirit of `utopia-php`: each is installed and used alone, in any app. Fast, clean, modern, with the best developer experience.
Pawabase will use them later, but **AX1S knows nothing about Pawabase**: no names, tables, keys or settings of it. These are libraries, not a platform.

Goals, in order: pleasant syntax, correct, fast, small.

## Facts already checked

- The names `ax1s`, `ax1s-core`, `-http`, `-middleware`, `-validate`, `-queue`, `-scheduler`, `-cache`, `-dns`, `-db` and `-migrate` were
  not on crates.io.
- The GitHub user name `ax1s` is taken. `gh` is signed in as `TechWithDunamix`.
- Rust 1.100.1 is installed; use edition 2024. The Mac is x86_64 with 16 CPUs.
- Versions already downloaded for Pawabase: hyper 1.13, hyper-util 0.1.22, http 1.6, http-body-util 0.1.5, matchit 0.8.4, tokio 1.55, serde 1.0.230, serde_json 1.0.157, tokio-postgres 0.7.19,
  deadpool-postgres 0.14.2, chrono 0.4.46, chrono-tz 0.10.4, croner 3.0.1, async-compression 0.4.55, hashbrown 0.17, smallvec 1.16, parking_lot 0.12, syn 2, tracing 0.1.

## Layout

```text
ax1s/
  Cargo.toml            workspace: shared versions, lints, release profile
  README.md             the whole syntax
  crates/
    core/  http/  middleware/  validate/  validate-macros/
    db/  db-macros/  migrate/  migrate-macros/
    queue/  queue-macros/  scheduler/  cache/  dns/
  each: Cargo.toml, README.md, src/, examples/, tests/
```

The macro crates are inner parts, exported again by their package. Nobody installs them by hand.

Who may depend on whom: everything may use `core`. `middleware` → `http`. `http` → `validate` (a feature, on by default, for `Valid`). `migrate` → `db`. `queue` → `db` (feature `postgres`).
`scheduler` → `db` (feature `postgres`, for `once_across`). `cache` and `dns` → only `core`. Nothing else.

## Build order

Each step ends with something that compiles, has an example that runs, and tests that pass. Commit at each step.

1. **Repo and `core`**
2. **`http`**, then compare it with Axum
3. **`middleware`**
4. **`validate`**
5. **`db`**
6. **`migrate`**
7. **`queue`** (memory first, then Postgres)
8. **`scheduler`**
9. **`cache`**
10. **`dns`**
11. The "All together" program of the README as an example that really runs; then correct the README wherever the real syntax had to differ, and remove its "design" note

`cache` and `dns` need only `core`, so they can be built beside the others.

## How each is built

### core
- `Error` is one boxed pointer: kind, code, message, details, source. `impl<E: std::error::Error + Send + Sync + 'static> From<E> for Error`, so `?` takes anything. For that to be allowed
  `Error` itself must **not** implement `std::error::Error` (the way `anyhow` does it).
- `Kind::status()` gives the HTTP number without needing `http`. An `internal` error never shows its cause to a caller.
- `pub type Result<T = (), E = Error>`. `OrError` gives `Option` and `Result` `.or_not_found(..)`, `.or_unauthorized(..)`.
- `IntoDuration` for `Duration` and `&'static str` only. A wrong literal may panic with a clear message, because only the developer can write one. Text from users goes through `duration::parse`,
  which returns an error. Same idea for sizes (`"5mb"`).
- `Id`: ULID layout, always increasing within a process. Document that an id is not a secret.
- `Backoff`: exponential, with a largest wait and jitter. The queue uses it.

### http
- On `hyper` and `tokio`; no HTTP engine of our own. `Request = http::Request<Body>` and `Response = http::Response<Body>`, so it fits the rest of Rust.
- One `matchit` router for each method (the same path may name its parameters differently for each method). A path that exists under another method answers 405 with `Allow`. `HEAD` uses `GET`.
- Parameters are kept as ranges into the path, not copied strings. `Path<T>` has a small serde deserializer of its own: one value, a tuple, or a struct; percent-decoded.
- `Handler` for functions of up to 8 arguments, by macro. All arguments are `FromParts`; the last may be `FromRequest` (takes the body). Use a marker type parameter to keep the two apart, as Axum
  does. Add `#[diagnostic::on_unimplemented]` so a wrong handler gives a readable compile error.
- `Use<T>`: values by type. Extractors list what they need (`fn needs`), and `listen` and `test` check every route against `.with(..)` first. This is the "says so when it starts" promise.
- Routes are functions with `#[get("/users/{id}")]` above them and plain arguments; the type of an argument says where it comes from (`pick.rs`), and the type of what is returned says what the answer is (`answer/shape.rs`). An app is `Axis::new(options! { … })`, without a chain of methods.
- `.wrap(..)`: a `Middleware` trait, plus a blanket implementation for `async fn(Request, Next) -> impl IntoResponse`. Each route's chain is put together once, at start. App-wide layers also wrap 404
  and 405, or CORS would break. First added is outermost, wherever `.wrap` stands among the routes.
- Safe by default: 2 MB body limit, time limit for reading headers, `TCP_NODELAY`, a panic in a handler is a 500 and not a dropped connection, accept errors wait and go on, SIGTERM and
  Ctrl-C let open requests finish.
- `app.test()`: calls the routes in memory. `Sse`, streaming bodies.
- Later: WebSocket, static files, TLS.

### realtime
- The WebSocket is the base: `#[ws("/path")]` is a route with a `Socket`. Topics, history and presence are added to it with a `Live`, and `serve` with the client in `js/` is one more layer on top.
- A topic is one log. A listener only has a place in it and a flag, never a queue. In Redis one script gives the number, keeps the message and publishes it, so a gap can be seen and filled.

### middleware
`Cors`, `Compress` (gzip, brotli; not under 1 KB, not for event streams, not twice), `Limit` (GCRA in memory, by address or a closure, old keys let go of; behind a proxy the address is only
taken from a header when told how many proxies to trust), `Timeout`, `RequestId`, `Secure` (headers), `Log`.

### validate
- `#[check(len(2..=50), email)]` is only method calls in another form: the derive writes `c.field("name", &self.name).len(2..=50).email()`. So adding a check is adding a method, and the macro
  stays tiny.
- `Option` that is `None` passes everything but `required`. Ranges keep the number's own type (no detour through `f64`). Names in errors follow `serde(rename)` and `rename_all`.
- `validate()` returns `ax1s_core::Error` with all fields in `details`.

### db
- `sql!("… {id} …")` is a proc macro: takes the literal apart at compile time, puts `$1` for each `{…}`, and keeps the values as parameters. `{{` is a brace. `+=` joins two and renumbers.
  **A value must never end up in the text.** Test that with quotes and SQL in values.
- `#[derive(Row)]` reads by column name, and names the column and the type when it does not fit.
- `deadpool-postgres` with prepared statements kept. TLS with rustls when the address asks for it: call `install_default()` with the `ring` provider, or two providers in one build make
  the first connection panic (this happened in Pawabase).
- Transactions roll back when dropped. `insert` for many rows uses `unnest`. `stream` uses `query_raw`.
- Unique, foreign key and not-null failures become `conflict` or `invalid`, not `internal`.

### migrate
- `migrations!("folder")` puts the files in the program. Order by the number in the name; two with one number is a compile error.
- A Postgres advisory lock, a table with name, checksum and time, one transaction for each file, `-- no transaction` at the top for things like `create index concurrently`, `-- down` for undoing.

### queue
- A `Store` trait: push, take, finish, retry, fail, extend, counts, failed, replay, wait. Memory and Postgres behind it.
- `push(..)` returns a builder with `IntoFuture`, so options are optional and one `.await` ends it.
- Postgres: `FOR UPDATE SKIP LOCKED`, a lease that is extended while a job runs, and `where id = $1 and attempt = $2` when finishing, so a worker that was slow cannot finish a job another has taken over.
- The worker takes only jobs it has a handler for, never more than it has room for, catches panics, and finishes what runs when it is stopped.
- Say in the docs, plainly: a job can run twice.

### scheduler
`croner` and `chrono-tz`. One loop that sleeps until the next time. No overlap of the same job. What was missed is not made up for. Expressions and zones are checked by `run` and `start`. `once_across`
claims `(name, time)` in Postgres.

### cache
Shards with a read lock for reads; a CLOCK bit per entry, so reading never takes the write lock; `hashbrown::HashTable` with the key stored once. `get_or` loads once for each key at a time, and an
error is not kept.

### dns
Written from scratch, no `hickory`. A, AAAA, CNAME, MX, TXT, NS, SOA, CAA, SRV, PTR. UDP, then TCP when the answer was cut off; EDNS 1232. The reader must survive any bytes: bounds, pointer loops,
largest name. Random ids and ports, and the question in the answer must match. The server never answers for zones it does not have (no open resolver), and handles wildcards, NXDOMAIN and empty answers with the SOA.

### auth
One crate, since `password`, `session`, `otp`, `passkey`, `oauth` and `token` share the store, the key and the limits against guessing; each still works alone. One small `Backend` (add, put, get, swap, take, list, hit) with memory, Redis and one table in three databases. Crypto from `ring` and `argon2`. Not in it: SAML, LDAP, client certificates, being a provider for others.

### image
One `Image` whose changes give it back, so nothing fails before it is written. Turning and colors wait until after resizing, which is quicker. Resizing with `fast_image_resize`, WebP with libwebp (feature `webp`), AVIF with `ravif` (off: slow). `Change` is a change as an address says it; `Images` makes each one once, within a limit on memory. Not in it: reading HEIC and AVIF, SVG, writing text.

### storage
One small `Backend` (put, read, info, remove, copy, list, and the parts of an upload) with S3, a folder and memory; everything else is made once on top. S3 has our own signer, checked against the examples that AWS publishes, and `reqwest`; no SDK. Tested against `s3s`, someone else's S3 server, behind a line that breaks. In a folder, a file is a plain file, and what is known about it is under `.ax1s`. Not in it: Azure, two places at once, versions.

## Quality

- Every module starts with `//!`; every public item has `///` with an example where it helps. Files under about 250 lines, one job each. Plain words.
- `#![forbid(unsafe_code)]` everywhere, unless a measurement shows it is worth it.
- No `unwrap` on anything a request can influence. Every queue, cache and buffer has a limit.
- Test what could go wrong, once each. README code must compile: use doc tests or examples.
- "Blazing fast" must be a number: the same hello, JSON and parameter routes in `ax1s-http` and Axum, release build, `oha`, a few seconds each, on a quiet machine. Being level with Axum is a good
  result. Publish what is measured, also when it is worse.

## Rules from the owner

- **Private.** `git init` here; a private GitHub repo `TechWithDunamix/ax1s` was agreed in principle. Never make it public, publish to crates.io, tag or release without asking.
- **No Claude attribution** in commits, PRs or files: no `Co-Authored-By`, no "Generated with".
- Do not make up commits or dates. Commit as the work is done.
- Build first, in useful steps; few tests and no lint loops while building. Be fast. Short updates in plain words.
- When something is unclear, choose, say why, and go on. Do not hand over a menu of options.
- Do not show passwords or keys in the chat. No personal details in requests to outside services.
- Do not touch the running Docker stacks. Docker has no free network ranges left: a new compose stack needs a `subnet` of its own.
- Tests that need Postgres: the container `pbcore-test-db` on `127.0.0.1:15440` can be used. Make a database called `ax1s_test`, and leave `former` alone: it is the owner's running Studio.
- `cargo test --workspace`, not `-p`: with `-p` cargo may build all dependencies again.

## After the ten

Then `storage`, `mail`, `websocket`, `pubsub`, `webhook`, `client`, `policy`, `crypto`, `config`, `trace`, `openapi`, `cli`. Much of the
knowledge for these is in `~/sillo.build/pawabase-core/crates` (Rust): read it for the hard parts, and write clean interfaces here instead of copying. Pawabase moves over one package at a time, after that.

## The prompt

Paste this to the next agent:

```text
Build AX1S in ~/sillo.build/ax1s: small, fast Rust packages that each work alone in any app, like utopia-php but in Rust. They are libraries, not a platform, and know nothing about Pawabase.

Read PLAN.md first, then README.md. README.md is the syntax to build towards; PLAN.md says how, in what order, and which rules to keep.

Start now with step 1 and go on through all ten packages in the order of the plan: core, http, middleware, validate, db, migrate, queue, scheduler, cache, dns. Really build them: no stubs, no
"todo", no pretend parts. If Rust does not allow a piece of the syntax, choose the nearest clean form, change README.md to match, and tell me.

After each package: it compiles, its example runs, its tests pass, and you commit. No Claude attribution in commits. Give me one or two short lines per package, in plain words.

Work quickly. Do not ask me about details; choose and tell me. Ask only before anything leaves this computer beyond the private repo TechWithDunamix/ax1s: publishing, making it public, tags or releases.

When all ten are done, run the "All together" program from the README for real, compare ax1s-http with Axum, and tell me the true numbers, what works, and what is missing.
```
