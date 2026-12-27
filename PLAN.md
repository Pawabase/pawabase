# Plan: move AX1S into Pawabase, and build Pawabase on it

Written 2026-12-27 for the agent that does the work. Nothing in this plan has been started. Read all of it before the first change.

## The goal

1. The AX1S packages live in this repo, in `crates/ax1s/`. They stay independent packages that anyone can install.
2. Pawabase is one clean program in `src/pawabase/`, with a folder for each part. The ten crates of today are gone.
3. Pawabase does its general work with AX1S. Axum, reqwest used directly, deadpool, lettre, webauthn-rs, jsonwebtoken and our own copies of the same ideas are gone.
4. Every address, answer and Studio page works as it does today.

This is a move and a port. It is not a redesign: see "Not in this plan".

## Where things are now

| What | Where |
| --- | --- |
| Pawabase in Rust | `~/sillo.build/pawabase-core`, branch `restructure`, local git only, no remote |
| AX1S | `~/sillo.build/ax1s`, branch `main`, last commit `e6c2409`, local git only, no remote |
| The older Pawabase in Python | `~/sillo.build/pawabase`. **Do not touch it** |
| The TypeScript client the addresses must fit | `~/sillo.build/_split/js` |

Pawabase today, in lines of Rust (`src` / `tests`) and number of tests:

| Crate | Lines | Tests | What it is |
| --- | --- | --- | --- |
| `kernel` | 6,168 / 383 | 7 | settings, database, keys, callers, policies, events, jobs |
| `auth` | 12,242 / 2,950 | 32 | people, sessions, ways to sign in, organisations |
| `studio` | 11,403 / 0 | **0** | answers Studio's pages |
| `functions` | 8,424 / 1,718 | 30 | deploying and running functions, schedules, webhooks |
| `files` | 5,581 / 1,829 | 17 | buckets, uploads, links, pictures |
| `tablo` | 4,243 / 610 | 5 | the data API |
| `realtime` | 4,241 / 882 | 11 | channels, presence, live queries |
| `mail` | 3,388 / 0 | 3 | provider, templates, what was sent |
| `pawabase` | 3,392 / 0 | 3 | the program, request logs, metrics, HTTPS |
| `sandbox` | 545 / 278 | 6 | Spin |

`docs/ARCHITECTURE.md` says how it fits together, `docs/BUILDING.md` the rules, `docs/API.md` every address.

## Rules

**Ask the owner first, each time:** pushing anywhere, creating a repo, publishing to crates.io, tagging, releasing, deploying, deleting something you did not make, anything that costs money.

- **No attribution.** No `Co-Authored-By`, no "Generated with", no mention of an AI in commits or files.
- Never print or commit `.env`, keys or passwords.
- Do not start other agents unless the owner asks.
- Stop only programs and containers you started yourself.
- Speak of "users" and "developers", never of "customers": there are none yet.
- Studio's design does not change. Only what answers it does.
- No care for old databases: the Rust version was never deployed. A fresh database is fine. The owner's own one (`former`) is not yours to change.
- Commit after each step that works. Many small commits, plain messages: `files: use ax1s-storage`.
- Do not lose time on lint or on tests of small things while moving code. Run what "How to check" says at the end of each step.

**The owner's Studio is running** at http://localhost:18650 from `pawabase-core/target/debug/pawabase` and `studio/dist/client`. So:
- work in a worktree of your own (step 0), not in this folder;
- never build into this folder's `target/`;
- do not touch the database `former` in the container `pbcore-test-db` (port 15440). Make databases of your own there.

**The Mac:** x86_64, 16 CPUs. Docker has 7.75 GB, mostly used; it ran out on 2026-12-27. Build Rust on the Mac, not in Docker. `sed -i ''`, no `timeout`, and zsh stops at a glob that matches nothing.

**Code style**
- Both keep their own: AX1S has `#![forbid(unsafe_code)]`, `max_width = 100` and `use_small_heuristics = "Max"`; use that for all once merged.
- Files of about 250 lines at most, each doing one thing it names in its first `//!` line. Plain short words. `///` says why, not what.
- No `unwrap` on what a request can influence. Everything held in memory has a limit. No dead code, no old way kept beside the new one.

## How it looks when it is done

```text
pawabase-core/
  Cargo.toml              the workspace, and the package `pawabase`
  README.md  LICENSE  Dockerfile  compose.yml  setup.sh  rustfmt.toml  release-plz.toml
  crates/
    ax1s/                 independent packages; each has its own version, README, tests, examples
      README.md  PLAN.md
      core/  http/  http-macros/  middleware/  validate/  validate-macros/
      db/  db-macros/  migrate/  migrate-macros/  queue/  queue-macros/
      scheduler/  cache/  dns/  realtime/  auth/  image/  storage/
      client/  mail/  webhook/          new, see step 2
  src/pawabase/
    main.rs               reads the command: serve, functions, health, version
    lib.rs                the parts, in one table
    app/                  App, settings, start and stop, TLS, news between servers
    engine/               what every part stands on
      access/  keys/  policy/  catalog/  events/  jobs/  audit.rs  seal.rs
    tables/               was tablo:      /rest/v1
    auth/                 was auth:       /auth/v1
    files/                was files:      /storage/v1
    realtime/             was realtime:   /realtime/v1
    functions/            was functions and sandbox: /functions/v1
      sandbox/            Spin; only `pawabase functions` uses it
    webhooks/             out of functions: /webhooks/v1
    mail/                 was mail:       /mail/v1
    control/              was pawabase/routes, request_log, metrics: /control/v1, /logs/v1
    studio/               was studio:     /studio/api
  tests/                  one file or folder for each part; common/ for what they share
  examples/               the AX1S shop
  bench/                  AX1S compare/, outside the workspace
  runner/                 stays: the JavaScript around a function
  studio/                 stays: the dashboard, in TypeScript
  docs/                   ARCHITECTURE, BUILDING, API
```

Every part in `src/pawabase/` has the same shape. `tables/` is the one to copy:

```text
tables/
  mod.rs          routes(), migrations(), start(): nothing that does work
  routes/         handlers, a file for each resource; manage/ for secret keys and Studio
  <the work>/     query/, write/, schema/ …: no addresses in it
  store/          SQL that more than one handler needs
  migrations/     its own SQL files
```

### Who may use whom

```text
studio → any part → engine → app → ax1s
```

- `crates/ax1s/*` never names Pawabase: no crate, table, key, address or setting of it. If someone without Pawabase would want a piece, it belongs there. If not, it belongs in `src/pawabase/`.
- A part never uses another part. They meet through events, jobs, and small traits the engine holds (as `Mailer` does today). Only `lib.rs` and `studio/` know them all.
- One crate no longer enforces this, so `tests/boundaries.rs` does: it reads the `use crate::…` lines and fails on a wrong one, and on `pawabase` anywhere in `crates/ax1s/`.
- `sql` text and database connections stay in `engine/` and in the `store/` and query folders of a part, never in `routes/`.

### Cargo

- The root `Cargo.toml` is the workspace and the package: `[lib] path = "src/pawabase/lib.rs"`, `[[bin]] path = "src/pawabase/main.rs"`, members `crates/ax1s/*` and `examples/shop`, exclude `bench`.
- Turn off Cargo's own search for examples and binaries, or `examples/` surprises you.
- AX1S packages keep `license = "MIT OR Apache-2.0"`; Pawabase keeps `Apache-2.0`. Give each AX1S package its own `version` line in place of the shared one.
- The lints of the AX1S workspace apply to AX1S packages only.
- Expect two versions of some libraries at first (`croner` 3 and 5). They go away with the port.

## The steps

Do them in order. At the end of each, everything compiles, all tests pass, and the program runs.

### 0. Get ready

1. `git worktree add ../pawabase-next -b ax1s restructure`, and work there. Leave the other worktrees and branches alone.
2. Build the old program once and keep the binary somewhere safe: `CARGO_TARGET_DIR=…/baseline cargo build --release`. It is what the new one is compared with.
3. Write down the numbers of the old one: memory at rest, size of the program, time to start, and requests a second with the slowest 1% for: a row by id, a list with a policy, a sign-in, a file of 10 KB, a function call.
   Use the same machine, database and tool for both, and run it twice: the Mac is busy.
4. Write `tests/contract/` (see "How to check"). **Do this before moving anything.** Studio's 11,403 lines have no tests, so this is what protects them.

### 1. Bring AX1S in

1. In a temporary clone of `~/sillo.build/ax1s`, move the paths with `git filter-repo` (it is installed): `crates/` → `crates/ax1s/`, `examples/` → `examples/`, `compare/` → `bench/`, `README.md` and `PLAN.md` → `crates/ax1s/`.
   Never run it in the original folder: it rewrites history.
2. Merge that clone into the branch with `--allow-unrelated-histories`, so all its commits stay.
3. Join the two `Cargo.toml` files and make one `Cargo.lock`.
4. Run the AX1S tests here. They need the containers `ax1s-pg` (15501), `ax1s-redis` (15502) and `ax1s-mysql` (15503). The last one is stopped: Docker ran out of memory. The MySQL tests have not run since the last
   two AX1S commits, so run them when there is room.
5. Leave `~/sillo.build/ax1s` as it is until the owner has seen the new one work.

### 2. What AX1S still needs

Pawabase uses things AX1S does not have. Add them **to AX1S**, as general features with tests and a place in the README, before the parts that need them. Look first: some may be there by now.

| Package | Missing | Needed by |
| --- | --- | --- |
| `http` | One route for any method. There is `route(METHOD, …)` for one | functions, webhooks |
| `http` | Calling the app from inside the program without a socket (`TestApp::send` does it, but only for tests) | Studio, `ctx.pawabase` in functions |
| `http` | A listener other than `TcpListener`, so that TLS can sit in front | HTTPS |
| `http` | Form uploads (`multipart/form-data`), read as a stream with a limit for each part | files |
| `http` | A folder of files with ranges, etags, compressed versions, and a page for unknown addresses | Studio's dashboard |
| `http` | TLS as a feature: certificate files, and certificates fetched by ACME | `TLS_DOMAINS` |
| `db` | `LISTEN` and `NOTIFY`, with a word when the connection was lost | news between servers |
| `db` | SQL put together while running, whose answer is JSON text that is passed on as it is | the data API |
| `db` | Settings for one transaction (`statement_timeout`, read only), and a second pool with another role | the SQL editor, functions |
| `queue` | Finished jobs that are kept and can be listed | the Runs page |
| `realtime` | Topics across servers through Postgres. Today it is memory or Redis, and Pawabase has no Redis | realtime |
| **`client`** new | Outgoing HTTP: time limits, retries, largest answer, and **refusing private addresses when connecting** (today `kernel::net`) | webhooks, OAuth, avatars, packages |
| **`mail`** new | SMTP and HTTP providers, text with HTML, attachments, a test sender | mail |
| **`webhook`** new | Signing and checking: Standard Webhooks, Stripe, GitHub, Paystack, Shopify, Slack (today `functions/webhooks`) | webhooks |

Follow the AX1S style the owner chose: options in one `options!{…}`, no long chains on the app, `?` everywhere, times as `"5m"`, README examples that run as tests. The base comes first and extras on top of it.

### 3. One crate, before any port

Move the ten crates into `src/pawabase/` **without changing what they do**. Still Axum, still deadpool. This keeps "moved" and "rewritten" apart, so a mistake can be found.

1. `kernel` → `engine/` and `app/`. Then `tablo` → `tables/`, `realtime`, `files`, `mail`, `auth`, `functions` with `sandbox`, `studio`, and last the old `pawabase` → `control/`, `app/` and `main.rs`.
2. Take webhooks out of functions into `webhooks/`.
3. Use `git mv`, so the history of each file stays.
4. Tests go to `tests/<part>/`. Those that started `functions-process` start the program itself with `functions`.
5. Add `tests/boundaries.rs`.
6. Take out the crates, the folder and what nothing uses any more. Then compare with the old program.

One large crate compiles more slowly than ten small ones. Measure an ordinary change before and after. If a small change takes more than about half a minute to try, make `functions/sandbox` a crate of its own again: Spin is the heavy
part, and little else changes with it.

### 4. The engine on AX1S

| Now | Becomes |
| --- | --- |
| `kernel::Error` | `ax1s_core::Error`. Keep every code, status and sentence |
| `deadpool-postgres`, `tokio-postgres` | `ax1s_db::Db`. `sql!` where the text is known, `Sql::raw` with `bind` where it is put together |
| `kernel::db::migrate` | `ax1s_migrate`, with a table for each part so that numbers do not clash |
| `kernel::jobs` | The worker of `ax1s_queue`, with a `Store` of ours on `pb.jobs`. That table is also what the Runs page shows, so keep its columns |
| The clock for schedules | `ax1s_scheduler` for our own cleaning. A project's own schedules are rows that people change, so they stay ours, with its time zone and cron reading |
| `kernel::limits` | `ax1s_middleware::Limit` |
| `kernel::net`, `reqwest` | `ax1s_client` |
| Axum: `Router`, `State`, `Json`, `Query`, layers | `ax1s_http`: `#[get("…")]`, plain arguments, `options!{ routes, groups, share, wrap }` |
| `Ctx`, `Admin`, `Open` | The same three, as `FromParts` arguments. **A handler must not be able to forget who is calling** |
| Tokens (`keys/tokens.rs`), ids (`ulid`) | `ax1s_auth::Tokens` with EdDSA; `ax1s_core::Id` |

Stay ours, as they are Pawabase itself: **policies**, the catalog, API keys and scopes, events saved in the same transaction as the change, sealing secrets.

Axum and `ax1s-http` cannot share one router, so this step touches every handler. Do not do that in one go: put `ax1s-http` in front and let what is not ported yet fall through to the old Axum router
(both speak `http::Request` and `http::Response`, only the bodies need joining). Port a part, take it out of the old router, compare, commit. Remove the bridge with the last part.

### 5. The parts, one after another

| | Part | What replaces its own code |
| --- | --- | --- |
| a | `control` | Small. Shows whether the pattern is right. Logs and compression from `ax1s-middleware` |
| b | `tables` | Mostly SQL of our own, which stays. Handlers and database calls change. It is the hot path: measure |
| c | `files` | `ax1s-storage` for folder, S3, links and uploads in parts; `ax1s-image` for pictures. Ours: buckets, policies, shares, the table of files. Its own S3 signer, picture code and disk cache go |
| d | `mail` | `ax1s-mail`. Ours: templates and versions, the list of what was sent, Sendly, limits |
| e | `realtime` | `ax1s-realtime`. Ours: rules for channels, changes to tables checked against the policy for each listener, live queries |
| f | `webhooks` | `ax1s-webhook`, `ax1s-client`, the queue. Ours: endpoints, deliveries, replay |
| g | `functions` | HTTP, queue and client only. Deploying, the bridge and Spin stay. Keep the process apart, without a password or key |
| h | `studio` | Handlers, and calling the app from inside |
| i | `auth` | **Last, and with the most care.** See below |

**Auth:** use the pieces of `ax1s-auth` on their own (passwords, authenticator apps, recovery codes, passkeys, OAuth, leaked passwords, throttling). Do not use its store for people and sessions: Pawabase has tables that Studio lists,
filters and joins. `webauthn-rs`, `jsonwebtoken` and `argon2` go. Keep the claims in the token: the TypeScript client and policies read them. Things to test by trying to break them: a used code used again, a refresh token used twice, two sign-ins at
once, a session that was ended, an account that does not exist answering like one that does, a passkey of someone else.

### 6. Clean up

1. No line left of Axum, tower, deadpool, lettre, webauthn-rs, jsonwebtoken, or the bridge. `cargo tree -d` explains every library that is there twice.
2. `Dockerfile` copies `src/` and `crates/`; build it once when Docker has room, and start `compose.yml` from nothing with `setup.sh`.
3. `docs/`: write ARCHITECTURE and BUILDING again for the new layout. API should not change.
4. Read every file once, as someone new. Names say what things are. Old crate names (`kernel`, `tablo`) are gone from the code, but **addresses and database schemas keep their names**.
5. Measure as in step 0 and put both columns in the final report.

### 7. Releases, switched off

As Appwrite does it: their Rust packages sit in `crates/utopia/` of `appwrite/appwrite`, and `release-plz.toml`, `.github/workflows/release-plz.yml` and `crates.yml` there are worth reading.

- Each package has a tag of its own, `ax1s/image/0.1.1`. Pawabase has plain ones, `2.0.0`.
- `release-plz` prepares a pull request with versions. Merging it makes the tag, and the tag publishes that one package. It makes no GitHub releases for packages.
- The job stops when the tag and the package's version differ.
- The first version of each package has to be published by hand. Later, each may have a read-only repo that shows only it.

Write the files, but let nothing run: no workflow may start by itself until the owner says so.

## How to check

**Contract** (`tests/contract/`): the most important check. Start the old program and the new one, each with a fresh database of its own, fill both with the same requests, then send both the same list of requests and compare status, headers that matter,
and the JSON without ids and times. The list covers every address in `docs/API.md`: as nobody, with a publishable key, signed in, as someone else, and with a secret key. A difference is a bug, unless it is written down with a reason.

**After each step**

```sh
cargo test --workspace                 # in parts that run side by side, as it is slow
cd studio && npm test && npm run typecheck
```

- the contract
- the TypeScript client's tests against the new program
- for a part with pages in Studio: open them in a browser, use them, and look for errors in the console

**Security, by trying:** without a rule a table is closed; nobody reads or changes another's row, file, channel or session; `../` in names; addresses into private networks; answers do not show that an account exists; secrets are not in logs.

**Done means:** all tests and the contract pass, Studio works on every page, nothing is slower than the old program by more than 5% or uses more memory without a reason in the report, and the owner has seen it run. Say what was not tested.

## Known weak spots

- **Two rewrites at once** is the danger. Steps 3 and 4 are apart for that reason. Do not improve things on the way: note them and go on.
- **`studio/`** has no tests. Look at it with your eyes as well.
- **`ax1s-storage`** never ran against a real S3, R2 or other bucket, only a test server. **`ax1s-auth`** never signed in with a real Google or GitHub account.
- **`ax1s-image`** cannot read HEIC, AVIF or SVG. Say so in the answer when someone uploads one and asks for another size.
- **Policies are decided twice**, in SQL and in memory. `crates/kernel/tests/policy_agreement.rs` holds them together: move it with the policy code and never skip it.
- **Two TLS libraries** in one program make the first connection panic. Keep one place that chooses (`kernel::crypto::choose_tls`).

## Not in this plan

Discussed with the owner on 2026-12-27. **Do not build any of it** without a clear yes. Do not make it harder to do later either.

- **Spaces:** each row belongs to a person, a team or everyone (`db.team("9").tasks.list()`); access is decided once for the space before the query, so lists stay fast in large tables. Today's conditions stay for the special cases. This would
  come after the port, in `engine/policy/`.
- **NoSQL first:** the owner would like documents as the default and Postgres as a product beside it. What stores them is not decided. During the port, Postgres stays.
- **An extension inside Postgres** that keeps even raw SQL within a space.
- No Postgres row-level security and no PostgREST. The owner wants a way of our own.
