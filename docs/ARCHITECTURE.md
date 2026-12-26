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

## The crates

| crate | address | what it does |
| --- | --- | --- |
| `kernel` | | what all the others stand on: settings, the database, keys, who is calling, policies, events, the queue |
| `tablo` | `/rest/v1` | the data API: tables, rows, policies, SQL |
| `auth` | `/auth/v1` | people, sessions, ways to sign in, organisations; who may use Studio |
| `files` | `/storage/v1` | buckets, uploads, links, pictures in other sizes; in a folder or in S3 |
| `realtime` | `/realtime/v1` | channels, presence, changes to tables, live queries |
| `functions` | `/functions/v1`, `/webhooks/v1` | deploying and running functions; events, schedules, the queue, webhooks both ways |
| `sandbox` | | Spin, inside our program |
| `mail` | `/mail/v1` | the project's email: provider, templates, what was sent |
| `studio` | `/studio/api`, `/logs/v1` | answers the pages of `studio/`, from the parts above |
| `pawabase` | | the program: puts the parts together, serves HTTPS, writes the logs |

The parts never use each other. Each needs only `kernel`; `pawabase` and `studio` are where they meet. `studio/` is the dashboard itself, in TypeScript. `runner/` is the JavaScript
that runs inside a sandbox around someone's function.

## A request

1. `pawabase` takes it, applies the limits, and `kernel::access` finds out who is calling from the key and the token.
2. The part's handler gets that as an argument: `Ctx`, `Admin` or `Open`. A handler cannot forget to ask.
3. For rows, `tablo` turns the address into one SQL statement. The table's policy is part of its `WHERE`, so Postgres never sends back a row the caller may not see. The same policies
   can also be checked in memory, for realtime, files and functions.
4. A change and the event about it are saved in the same transaction. Nothing happens without its event, and no event is sent for something that was undone.

## A function

Code is checked, its npm packages are fetched and bundled, and the result is saved as a version. A call goes over a private socket to the functions process, which runs it in a sandbox
that is thrown away afterwards. When the code asks for something (`ctx.pawabase`, `ctx.sql`, `ctx.cache`, `ctx.queue`, `ctx.emit`), the question comes back to Core with a word that
only that call has, and Core decides. The process ends by itself after ten minutes without a call.

What nobody waits for goes in the queue, a table in Postgres: events, schedules, incoming webhooks, deliveries, email. A run whose server stops is picked up again, so a function that
runs on its own can run twice and should be written for that.

## What is where in Postgres

`public` holds the project's own tables. Ours are in `pb` (kernel), `auth`, `fn`, `files`, `realtime`, `mail`, `tablo`, `control` (the program) and `studio`; each part makes and changes only its own. SQL that people
write in a function signs in as `pawabase_sql`, a role that cannot see any of them.
