# Building Pawabase

One Rust program beside Postgres. Started as `pawabase` it is Core; it starts itself again as `pawabase functions`, which holds Spin.

How the parts fit together is in [ARCHITECTURE.md](ARCHITECTURE.md). This page is how to change them.

## Where things go

Every crate under `crates/` is laid out the same way. `crates/tablo` is the one to copy.

| folder or file | what is in it |
| --- | --- |
| `lib.rs` | what the crate gives to the program: `install`, `MIGRATIONS`, and nothing that does work |
| `routes/mod.rs` | every address of the crate, in one table |
| `routes/<resource>.rs` | the handlers of one resource: read the request, ask the modules beside it, shape the answer |
| `routes/manage/` | the same for what only Studio and secret keys may do |
| a folder for each part of the work | such as `query`, `deploy`, `webhooks`: the logic, with no addresses in it |
| `store/` | SQL that more than one handler needs |
| `jobs/` | what runs by itself: sweeping, writing down, the clock |

To add an address: write the handler in the resource's file, add one line to the table in `routes/mod.rs`, and note it in [API.md](API.md).

A file does one thing and says it in its first lines (`//!`). Everything another file uses has a `///` that says what the code cannot: why, and what to watch for. Most files stay
under 250 lines. `cargo fmt` before every commit.

## Rules

- **Parts never use each other**, only `kernel`. A part is one function: `pub async fn install(app: &Arc<App>) -> anyhow::Result<axum::Router<Arc<App>>>`, and
  `pub const MIGRATIONS: kernel::db::Migrations`. `install` also registers job handlers (`app.jobs.handle("kind", ..)`) and event sinks (`app.events.sink(..)`).
- Another part's data is read through events or a job, not its tables. `kernel::jobs::NewJob` with kind `mail` (target: the address, payload:
  `{"subject","text","html"}`) sends an email; `auth` handles it.
- **Who may call** is said by the handler's argument: `Ctx` (any key of the project; `ctx.user()?` for someone signed in; `ctx.is_service()` past policies), `Admin` (a secret key or Studio),
  `Open` (no key). Management addresses are under `/<part>/v1/manage/...` and take `Admin`. Never read keys or tokens yourself.
- **SQL**: values are always parameters. Names go through `kernel::policy::ident` after being found in the catalog. System tables: schema `pb` (kernel), `auth`, `fn`, `files`, `realtime`; each part makes and
  uses only its own schema. Use `client.prepare_cached` on hot paths. Tables a list of can grow need an index for how they are listed and something that lets go of old rows.
- **Secrets** at rest go through `app.seal` with a purpose; random words through `kernel::crypto::word`; what only has to be recognised is stored as `sha256`. Never log one, never send one back after it was made.
- **Errors** are `kernel::Error`; a message is a plain sentence for a person. Never leak whether an account exists.
- Lists are always paged (`page`, `per_page` up to 200, or `before` a cursor) and always have filters. Answers: `{"data": [...], "page", "per_page", "total"}`.
- Every change under `manage` calls `kernel::app::audit(...)`.
- Addresses and JSON stay what the TypeScript client (`~/sillo.build/_split/js/src`) sends and reads, except where it is about flows.
- What a request asks for has a limit: size, time, count. Nothing in memory grows without one.
- Code: small files named for what they do, plain words. No `unwrap` on anything a request can influence. No dead code.
- Outgoing requests to addresses someone gave (webhooks, OAuth, avatars) must not reach private networks: use `kernel::net::public_client()` (it refuses private addresses at connect time).

- Every program calls `kernel::crypto::choose_tls()` first. Our dependencies bring two TLS libraries, and without a choice the first connection ends the program.

## Tests

`docs/test-db.sh` starts a Postgres for them on port 15440 (`TEST_POSTGRES` names another). Functions also need esbuild: set `ESBUILD` to it.

```sh
cargo test --workspace                     # everything, from one build
cargo test --workspace -- webhooks         # what has "webhooks" in its name
cd studio && npm test && npm run typecheck
```

Keep to `--workspace`: with `-p` cargo picks other features for our dependencies and builds them all again.

`kernel::testing::app("name", &[MIGRATIONS])` makes a fresh database of that name and opens an `App`; `kernel::testing::Client` sends requests to a router in memory. Test what could
go wrong for a user or let someone in who should not be, not what cannot fail.
