# How Pawabase is built

One Rust program and Postgres. The program is started twice: as `pawabase` it is Core, and Core starts `pawabase functions` when a function is first called.

```text
   apps, Studio
        |
        v
  +-------------- Core (pawabase) --------------+        +-- pawabase functions --+
  |  keys, limits, who is calling               |  run   |  Spin: a new sandbox   |
  |  data API · sign-in · files · realtime      | -----> |  for every call        |
  |  mail · functions · webhooks · Studio       | <----- |  no password, no key   |
  |  the queue and the clock                    |  ask   +------------------------+
  +----------------------+----------------------+
                         v
        Postgres: data, users, events, the queue
```

## Where things are

```text
crates/ax1s/   AX1S: small packages for any program. They know nothing of Pawabase
src/pawabase/  the program, in one crate
runners/       one folder per runtime; javascript/ is the JavaScript that runs inside a sandbox around someone's function
studio/        the dashboard, in TypeScript
tests/         each part, from the outside
```

In `src/pawabase`:

| folder | address | what it does |
| --- | --- | --- |
| `engine` | | what all the others stand on: settings, the database, keys, who is calling, policies, events, the queue |
| `tables` | `/rest/v1` | the data API: tables, rows, policies, SQL |
| `auth` | `/auth/v1` | people, sessions, ways to sign in, organisations; who may use Studio |
| `files` | `/storage/v1` | buckets, uploads, links, pictures in other sizes; in a folder or in S3 |
| `realtime` | `/realtime/v1` | channels, presence, changes to tables, live queries |
| `functions` | `/functions/v1`, `/webhooks/v1` | deploying and running functions; events, schedules, the queue, webhooks both ways. `functions/sandbox` is Spin, inside our program |
| `mail` | `/mail/v1` | the project's email: provider, templates, what was sent |
| `control` | `/control/v1` | the project itself: keys, settings, logs, numbers |
| `studio` | `/studio/api`, `/logs/v1` | answers the pages of `studio/`, from the parts above |
| `server` | | starts, listens, serves HTTPS, stops |
| `parts.rs` | | puts the parts together |

The parts never use each other. Each needs only `engine`; `control`, `parts.rs`, `server` and `studio` are where they meet. `tests/boundaries.rs` fails when one reaches for another.

## A request

1. `server` takes it, applies the limits, and `engine::access` finds out who is calling from the key and the token.
2. The part's handler gets that as an argument: `Ctx`, `Admin` or `Open`. A handler cannot forget to ask.
3. For rows, `tables` turns the address into one SQL statement. The table's policy is part of its `WHERE`, so Postgres never sends back a row the caller may not see. The same policies
   can also be checked in memory, for realtime, files and functions.
4. A change and the event about it are saved in the same transaction. Nothing happens without its event, and no event is sent for something that was undone.

## A function

Code is checked, its npm packages are fetched and bundled, and the result is saved as a version. A call goes over a private socket to the functions process, which runs it in a sandbox
that is thrown away afterwards.

A function is its `source` and, when it wants them, `files` beside it: `{"lib/mail.ts": "…"}`, imported as `./lib/mail`. They are versioned with it, so restoring a version brings them
back. Paths stay inside the function (no `..`, nothing absolute, no `package.json` or `node_modules`), at most 64 files of 256 KB each and 1 MB together. When the code asks for something (`ctx.pawabase`, `ctx.sql`, `ctx.cache`, `ctx.queue`, `ctx.emit`), the question comes back to Core with a word that
only that call has, and Core decides. The process ends by itself after ten minutes without a call.

What nobody waits for goes in the queue, a table in Postgres: events, schedules, incoming webhooks, deliveries, email. A run whose server stops is picked up again, so a function that
runs on its own can run twice and should be written for that.

## What is where in Postgres

`public` holds the project's own tables. Ours are in `pb` (engine), `auth`, `fn`, `files`, `realtime`, `mail`, `tablo` (tables), `control` and `studio`; each part makes and changes only its own. SQL that people
write in a function signs in as `pawabase_sql`, a role that cannot see any of them.
