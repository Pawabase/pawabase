<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <img src="docs/assets/banner.svg" alt="Pawabase: the complete backend for modern apps" width="100%">
  </picture>
</p>

<p align="center">
  Pawabase is a product-first platform for going from idea to launch at the speed of a conversation.
  <br>
  Give your app sign-in, data, files, automation, email and realtime, already connected, with one workspace to run it all.
</p>

<p align="center">
  <a href="https://github.com/Pawabase/pawabase-docs"><b>Documentation</b></a> ·
  <a href="#pawabase-cloud"><b>Pawabase Cloud</b></a> ·
  <a href="#everything-your-app-needs"><b>Features</b></a> ·
  <a href="https://github.com/Pawabase/pawabase-python"><b>Python</b></a> ·
  <a href="https://github.com/Pawabase/pawabase-js"><b>TypeScript</b></a>
</p>

---

## Build the product, not the backend

Every app needs the same things before anyone can use it: people signing in, data that is kept safe, files, live
updates, email, and work that happens in the background. Pawabase is all of it, set up and connected on day one, so
a small team can move like a big one.

- **Launch in days, not quarters.** Start with a working backend instead of a blank page.
- **One place for everything.** Your data, your users, your email and what went wrong, in a single workspace.
- **Change things safely.** Try an idea on a branch, release it when you are ready, roll it back if you are not.
- **Predictable costs.** Simple pricing, with no surprise bills as your users grow.
- **Room to grow.** The same setup carries you from your first user to your millionth.

## Everything your app needs

### Your users

- **Sign-in people trust.** Email and password, social sign-in, magic links and two-step verification.
- **Teams built in.** Organizations, roles, permissions and invitations, ready to use in your app.
- **Control over who gets in.** Sign-up rules, password policy, session and device management, domain restrictions.

### Your data

- **Create a table and use it straight away.** Full-text search, sorting, filtering and relations work from the start.
- **Works with the database you already have.** Bring your own, or start fresh in minutes.
- **A real SQL editor.** Write queries with suggestions, save the useful ones, share them with your team.
- **Rules you can read.** Say who can see and change what in plain conditions. The same rules protect your data,
  your files and your live updates.
- **Know the moment data changes.** Get told when a record is added, changed or removed, including changes made
  outside your app (on PostgreSQL and SQLite).
- **Typed clients, generated for you.** TypeScript and Python types that match your data, always up to date.

### AI, built in

- **One gateway for every model.** Connect OpenAI, Anthropic, Gemini, Mistral, Groq or any OpenAI-compatible server once,
  then call them by name. Keys stay on the server, every call is logged with its tokens and cost, and a model can fall back to another.
- **Search by meaning.** A vector field on any table, filled in for you each time a record is saved, finds records by
  what they say rather than which words they use.
- **Answer from your own data.** Workflow blocks to ask a model, embed text, search by meaning and answer a question from your records.
- **Manage Pawabase with AI.** Connect ChatGPT, Codex or Claude through MCP to inspect and change environments, resources,
  records, SQL, flows, secrets and operations through the same validated management API. [Connection guide](docs/mcp.md).

### Files and live moments

- **Files without the fuss.** Upload, store and share files with expiring links, and resize images on the fly.
- **Realtime that feels alive.** Live updates, chat-style channels, and who is online right now.

### Email that looks like a product

- **A visual email editor.** Design beautiful emails by dragging blocks, with a live preview for desktop and phone.
- **Ready-made templates.** Welcome, receipts, password resets, invitations and more, all yours to edit.
- **See every message.** What was sent, to whom, whether it arrived, and one click to try again.
- **Your brand, applied everywhere.** Set your name, colors and support address once.

### Work that runs by itself

- **Build workflows by drawing them.** Connect blocks, or write Python when you want full control.
- **Start them your way.** On a schedule, when something happens in your app, or when another service calls.
- **Failures are handled.** Failed work retries on its own, and anything that gives up waits for you to look.
- **Tell other systems what happened.** Send webhooks when things happen, and receive them securely.

### One workspace to run it all

- **Studio.** Your data, users, files, email, workflows and settings in a single, clean dashboard.
- **Activity at a glance.** What your app is doing and what went wrong, with logs, alarms that email you, and a
  public status page for your users.
- **Real environments.** Development, staging and production side by side, each with its own keys and settings.
- **Releases and branches.** Ship a change when it is ready, and go back if it is not.
- **Backups and security.** Snapshots you can restore, key and secret rotation, custom domains and a firewall.

## Why teams choose Pawabase

| | |
| --- | --- |
| **Fewer tools to stitch together** | Sign-in, data, files, email and automation share one set of rules and one place to look when something is wrong. |
| **Everyone can follow along** | Rules, workflows and emails are readable, so designers, product managers and developers all see what the app does. |
| **Built for real products** | Teams, environments, releases, alarms and backups are part of it from the start, not something you add later. |
| **Familiar underneath** | Standard databases, standard storage and standard web technology, so nothing you build is a dead end. |

## Pawabase Cloud

Prefer not to run anything yourself? Pawabase Cloud gives you a project with its own database in about a minute, and
bills by simple subscription. It is in pre-launch.

## Learn more

To run the runtime directly on Linux without Docker, use the [systemd deployment](systemd/README.md).

| | |
| --- | --- |
| [Documentation](https://github.com/Pawabase/pawabase-docs) | Guides, tutorials and reference |
| [Python library](https://github.com/Pawabase/pawabase-python) | For Python apps and scripts |
| [TypeScript client](https://github.com/Pawabase/pawabase-js) | For web and mobile apps |
| [MCP connection guide](docs/mcp.md) | Manage Pawabase from ChatGPT, Codex, Claude, and Docker |
| [Upgrading](docs/upgrading.md) | Moving an older installation forward |
| [Architecture](ARCHITECTURE.md) | How it is built, for contributors |
| [Deploying to API planes](#deploying-pawabase-to-api-planes) | Tag-driven releases across regions (this repository is private, so the operations docs live here) |

## Deploying Pawabase to API planes

How releases reach the servers that run Pawabase Cloud's projects. Push a tag, and every API plane gets the release: one image is built in CI,
each plane pulls it, checks it can reach **its own** data plane, starts it, verifies it, and rolls back by itself if anything is wrong. The
scripts, workflows and tests are in [`deploy/`](deploy/) (full reference: [`deploy/README.md`](deploy/README.md)).

### The model

A **cell** is one region: one API server (runtime, workers, scheduler, agent service) paired with its **own** data server (PostgreSQL behind
PgBouncer, MinIO, Redis). Nothing is shared between cells. [`deploy/topology.yml`](deploy/topology.yml) lists them; a cell's code is the plane
code registered in Cloud (`pawacloud planes:add <code> ...`). Hosts, ports and URLs live in that file; passwords and keys live in GitHub
Environments, two per cell: `<cell>` (API server, used by every tag) and `<cell>-data` (data server, used only to bootstrap or change it, with
required reviewers). The data key is only in `<cell>-data`, so a tag deploy can never reach a database server.

### Shipping a release

```sh
git checkout main && git pull
git tag v1.4.0 && git push origin v1.4.0        # stable tags must be on main
```

[`release.yml`](.github/workflows/release.yml) then: checks the tag and the topology, builds one image (`ghcr.io/<owner>/<repo>:<tag>`), plans the
rollout, deploys the **canary** cell, and only if it is healthy rolls out to the rest two at a time (any failure stops it), then creates the
GitHub release. Per cell the on-server script ([`remote/deploy-plane.sh`](deploy/remote/deploy-plane.sh)) does:

1. take a lock (one deploy per server);
2. guards on `.env` (below);
3. pull the tag and run a **preflight**: the *new image* runs `agent check` with this plane's real configuration, testing Postgres and S3 on this
   cell's data server. If that fails nothing has been touched;
4. install the compose file of that tag and the rendered `.env`, start, wait until every container is running and healthy, run `agent check`
   again inside the running agent;
5. on failure, put the previous version back.

| Tag | Goes to |
| --- | --- |
| `v1.4.0` | every cell: canary first, then the rest |
| `v1.4.0-rc.1` | only cells with `prerelease: true` (staging); the image is built either way |
| `[destructive-migration]` in the tag message | as above, but a failure is **never rolled back automatically**: it stops for a person |

Actions → **Release** → *Run workflow* also redeploys or **rolls back** (run an older tag), limits the run to some `cells`, and has `dry_run`
(preflight only, nothing changes).

### What a deploy refuses to do

- change `PAWABASE_AGENT_SECRET_SEED`, `PAWABASE_MASTER_KEY`, `PAWABASE_JWT_MASTER_SECRET` or `PAWABASE_INTERNAL_SECRET` on a plane that already has
  them: they derive or encrypt what projects hold (`allow_secret_change` overrides it, almost never wanted);
- overwrite a `.env` that was edited by hand (the message lists the keys that differ, never the values). The first deploy to a plane built by hand
  adopts its `.env` and keeps a copy;
- run twice at once on one server;
- touch anything when the preflight fails.

Exit codes of `deploy/bin/deploy-cell.sh`: `0` deployed, `1` failed and the previous version was restored, `2` failed and the restore failed
(act now), `3` left for a person (destructive migration, or no previous version), `4` refused before anything changed.

### One-time setup of a cell

1. **Servers.** An API server and a data server, each with Docker and a non-root `deploy` user in the `docker` group. DNS and Caddy on the API
   server as in the Cloud deployment guide.
2. **Keys.** One deploy key per server (never the provider's root `.pem`), the server's host key pinned:
   ```sh
   ssh-keygen -t ed25519 -f deploy-eu-1-api -N "" && ssh-keygen -t ed25519 -f deploy-eu-1-data -N ""
   ssh-copy-id -i deploy-eu-1-api.pub deploy@<api server> && ssh-copy-id -i deploy-eu-1-data.pub deploy@<data server>
   ssh-keyscan -H <api server> > known_hosts_api && ssh-keyscan -H <data server> > known_hosts_data
   ```
3. **Topology.** Add the cell to [`deploy/topology.yml`](deploy/topology.yml) (`canary: true` on the first, `prerelease: true` on a staging cell), then
   `pip install pyyaml && python3 deploy/lib/topology.py validate`. `... matrix --tag v1.0.0` shows who would get a tag, and in what order.
4. **GitHub Environments** `<cell>` and `<cell>-data` (Settings → Environments; reviewers on `<cell>-data`), with these secrets:

   | Environment | Secrets |
   | --- | --- |
   | `<cell>` | `SSH_PRIVATE_KEY`, `SSH_KNOWN_HOSTS`, `PLANE_INTERNAL_SECRET`, `PLANE_JWT_SECRET`, `PLANE_MASTER_KEY`, `STUDIO_SECRET`, `AGENT_SEED`, `AGENT_ADMIN_PASSWORD`, `CORE_DB_PASSWORD`, `DP_REDIS_PASSWORD`, `DP_MINIO_ROOT_PASSWORD`, `DP_CA_B64` (printed by the bootstrap); optional `MAIL_*`, `REGISTRY_USER`, `REGISTRY_TOKEN` |
   | `<cell>-data` | `DATA_SSH_PRIVATE_KEY`, `DATA_SSH_KNOWN_HOSTS`, `DP_PG_ADMIN_PASSWORD`, `DP_PGBOUNCER_PASSWORD`, and the **same values** of `DP_REDIS_PASSWORD`, `DP_MINIO_ROOT_PASSWORD`, `CORE_DB_PASSWORD`, `AGENT_ADMIN_PASSWORD` |

   Generate with `openssl rand -hex 32` (`-hex 24` for `AGENT_SEED`, `-hex 20` for the two role passwords). **`AGENT_SEED` can never change once a
   project exists** (every project's database password derives from it) and the master key encrypts data in the plane's database: keep copies
   outside GitHub. For a plane that already runs, use the values it already uses.
5. **Bootstrap** (Actions → *Bootstrap a cell*): the cell, `both`, a first tag, `dry_run` on and read it; then off. It sets up the data server
   (files, certificate, firewall that admits only this cell's API server, the runtime's database and role, the agent's administrator role, the
   bucket), then the API server. The run summary shows `DP_CA_B64` (the data server's public certificate): store it in `<cell>`, run the `api`
   part again.
6. **Connect to Cloud.** On the API server `docker compose exec agent python -m pawabase_server agent key create cloud` (shown once), then
   `pawacloud planes:add <cell> --name <region name> --region <code> --url https://<api> --agent-url https://<agent> --prompt --check`.

The data server is **never changed by a tag**. Data-server changes and backups go through Actions → *Data plane* (approval, backup first).

### Tests

`deploy/tests/run.sh` (needs Docker; also the `deploy` job in CI) runs the real scripts end to end against a local registry, two fake API servers
reached over SSH and a stand-in image: planning, first deploy and upgrade, an unhealthy release rolling back, dry run, preflight refusal, the
secret and hand-edit guards, a destructive release, two deploys at once, independent cells, and the data-server render and dry run. It cannot cover a
real Postgres/MinIO/Redis behind PgBouncer, systemd and iptables on a data server, a CDN, or GitHub itself: run *Bootstrap* and *Release* with
`dry_run` on a first cell before relying on them.

## License

BSD-3-Clause
