# Building Pawabase

One Rust program beside Postgres. Started as `pawabase` it is Core; it starts itself again as `pawabase functions`, which holds Spin.

| crate | what |
| --- | --- |
| `kernel` | settings, database, keys and tokens, who is calling, policies, the list of tables, events, jobs. Everything uses it; it uses nothing of ours |
| `tablo` | `/rest/v1`: the data API, tables, policies, SQL |
| `auth` | `/auth/v1`: people, sessions, sign-in; Studio's own sign-in |
| `functions` | `/functions/v1`, `/webhooks/v1`: deploying and calling functions, schedules, event triggers, webhooks both ways, the jobs' history |
| `sandbox` | Spin, run inside our program |
| `realtime` | `/realtime/v1` |
| `files` | `/storage/v1` |
| `pawabase` | the program: puts the parts together, HTTPS, starts and watches the functions process |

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
- Code: small files named for what they do, comments only for a why, plain words. No `unwrap` on anything a request can influence. No dead code.
- Outgoing requests to addresses someone gave (webhooks, OAuth, avatars) must not reach private networks: use `kernel::net::public_client()` (it refuses private addresses at connect time).

## Tests

`DATABASE_URL` for tests is `postgres://postgres:postgres@127.0.0.1:15440/<name>`; `kernel::testing::app("name", &[MIGRATIONS])` makes a fresh database of that name and opens an `App`; `kernel::testing::Client`
sends requests to a router in memory. `cargo test -p pawabase-<crate>`. Test what could go wrong for a user or let someone in who should not be, not what cannot fail.
