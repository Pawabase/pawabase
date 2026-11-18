# Deploying Pawabase to API planes

Push a tag and every API plane gets the release, **blue/green, without dropping a request**. Nothing is pulled from an image registry: each plane **fetches that tag of this repository from GitHub and builds it on the server**, checks it can
reach **its own** data plane, starts it next to the running version, moves traffic over only once it is healthy, and goes back by itself if anything is wrong.

```
git tag v1.4.0 && git push origin v1.4.0
        │
        ▼  .github/workflows/release.yml
   guard ─► plan ─► canary cell ─► remaining cells (2 at a time) ─► GitHub release
                                     │ each cell: preflight ─► deploy ─► verify ─► (roll back on failure)
                                     ▼
                  deploy/bin/deploy-cell.sh ──ssh──► deploy/remote/deploy-plane.sh   (on the API server)
```

## The model: cells

A **cell** is one region: one API server paired with its own data server (Postgres + PgBouncer, MinIO, Redis). Nothing is shared between
cells. `deploy/topology.yml` lists them; the cell code is the plane code you register in Cloud (`pawacloud planes:add <code> ...`).

| File | What |
|---|---|
| `topology.yml` | hosts, ports, URLs, which cell is the canary or a staging cell. No secrets. |
| `lib/topology.py` | validates the topology, plans the rollout, renders each server's `.env` from topology + secrets |
| `bin/deploy-cell.sh` | **what a tag runs**: bundle → ssh → the on-server script |
| `remote/deploy-plane.sh` | on the API server: lock, guards, pull, preflight, start the idle slot, switch the edge, verify, roll back |
| `remote/docker-compose.yml` | the API plane as deployed: edge, `gateway-blue`, `gateway-green`, worker, scheduler, agent |
| `bin/bootstrap-data.sh`, `data-plane/` | the data server: files, certificate, firewall, roles, bucket, backups. Never run by a tag. |
| `.github/workflows/release.yml` | tag → build → canary → rest → release |
| `.github/workflows/deploy-cell.yml` | one cell's deploy (reused by Release and Bootstrap) |
| `.github/workflows/bootstrap-cell.yml` | a new region, by hand |
| `.github/workflows/data-plane.yml` | data-server changes and backups, by hand, behind an approval |
| `tests/run.sh` | the whole path in Docker (runs in CI as the `deploy` job) |

## How a deploy gets the code
The release workflow does not build or push an image. It gives each plane three things: the tag, the repository (`GIT_REPO`, taken from the workflow), and a short-lived token (`GIT_TOKEN`, from the GitHub App). The plane runs `git fetch --depth 1 <repo> tag` into `.deploy/src/<tag>`, then `docker build` there (the last three builds are kept). `deploy/tests/source.sh` tests exactly this, with a local git repository and tags, in Docker.

## What a deploy does, and refuses to do

Each API server runs an **edge** (nginx on `127.0.0.1:<gateway_port>`, the address Caddy or Openship points at) and two gateway slots, `blue` and
`green`. One slot is live; a deploy builds the other.

1. **Lock** (one deploy per server at a time).
2. **The server's `.env` is never replaced.** Once a plane has a `.env`, it belongs to the server: a release keeps every value in it, adds only the keys it does
   not have yet (so a new version can start), and lists by name, never by value, where the topology would have set something different (`+` added, `~` kept
   as it was). Edits made on the server therefore survive every release; to change something durably, edit the server's file, or put non-secret settings in
   `topology.yml` and secrets in GitHub and run the release with `sync_env` ticked (the explicit opt-in: it replaces the file with the rendered one, a backup is
   kept, and it still refuses to change `PAWABASE_AGENT_SECRET_SEED`, `PAWABASE_MASTER_KEY`, `PAWABASE_JWT_MASTER_SECRET` or `PAWABASE_INTERNAL_SECRET`
   unless `allow_secret_change` is ticked too). The first deploy of a plane installs the rendered `.env` (or adopts one built by hand, keeping a copy).
3. **Fetch the tag** from GitHub (git; a one-hour read-only token from your GitHub App if the repository is private) and **build the image on the server**. **Preflight:** run the *new image* once with the plane's real configuration and `agent check`, which tests Postgres and S3 on
   this cell's data server. If it fails, nothing has been touched.
4. **Start the idle slot** on the new image, beside the live one, and wait until it is healthy and answers `/health`. Users are still on the old slot.
5. **Move traffic:** the edge's config is rewritten, tested (`nginx -t`) and reloaded. nginx drains in-flight requests on the old slot; new ones go to the new
   slot. The deploy checks the answer really comes from the new slot (`X-Pawabase-Slot` response header).
6. **Switch worker, scheduler and agent** to the new image and check the agent can reach the data plane.
7. **Drain and stop the old slot** (10 s by default, `PAWABASE_DRAIN`). Until this point it is still running, so going back is instant.
8. **On failure** before step 5 the old slot never stopped serving and the new slot is removed. After step 5 the edge is pointed back at the old slot and
   the other services get their previous image, unless the release is marked destructive.

**Migrations must work for two releases at once.** The new gateway migrates the database while the old one is serving, and the old workers run until
step 6. Write migrations expand-then-contract: add columns/tables in one release, stop using the old ones, drop them in a later release. A release that
cannot do that must carry `[destructive-migration]` (see Shipping); it is never rolled back automatically.

Long-lived connections (WebSocket, SSE) on the old slot are closed when it stops; clients reconnect to the new one.

The first deploy onto a plane built before blue/green (one gateway called `pawabase`) cannot be seamless: that gateway stops a few seconds before the edge
starts, to hand over the port. Every deploy after that is.

Exit codes of `deploy-cell.sh`: `0` deployed · `1` failed, previous version still serving or restored · `2` failed and the restore failed (act now) ·
`3` left for a person (destructive migration, or no live previous version) · `4` refused before anything changed.

## One-time setup

### 1. GitHub (once)
| What | Where | |
|---|---|---|
| `APP_ID`, `APP_PRIVATE_KEY` | repository secrets | your GitHub App (below): it makes the one-hour tokens |
| `PRIVATE_SSH_KEY` | repository secret | the private key that logs in to the API server (the whole file, `BEGIN` and `END` lines included) |
| `SSH_KNOWN_HOSTS` | repository secret, optional | `ssh-keyscan -H <api host>`: pins the server's host key. Without it the first key seen is trusted (a warning says so) |
| one **environment** named like the cell (`ng-lagos-1`) | Settings → Environments | empty: every generated secret of the cell is stored in it |

The GitHub App: Settings → Developer settings → GitHub Apps → New. Repository permissions **Contents** read (the servers fetch tags with it; **write** if you also want the Release workflow to create GitHub releases), **Secrets** read & write (the pipeline stores the passwords it makes), **Metadata** read. No webhook. Install it on this repository only, generate a private key, and store the id and key as the two secrets above.

### 2. The servers
Each server needs a login with `sudo` (on Ubuntu cloud images that is `ubuntu`) that `PRIVATE_SSH_KEY` can log in to. The pipeline installs Docker, git and Caddy itself and creates its directories.

A data server **with no public address** is reached through the API server: set `data.ssh_via: api` and `data.ssh_key_on_api` (the private key that is stored on the API server and logs in to the data server, for example `~/keypair.pem`). GitHub's runner logs in to the API server, and that server runs the connection to the data server (`deploy/ci/ssh-setup.sh` and an `ssh` stand-in do this, so the other scripts need no changes). `deploy/tests/ci-ssh.sh` tests it in Docker with real keys. The data server needs outbound internet once, to install Docker.

### 3. What the pipeline makes for you
The Bootstrap workflow's first job (`deploy/bin/generate-secrets.sh`) creates the random values and stores them as secrets **of the cell's one environment**, through the GitHub App. Nobody types, sees or copies them:

| Secrets | Size |
|---|---|
| `PLANE_INTERNAL_SECRET`, `PLANE_JWT_SECRET`, `PLANE_MASTER_KEY`, `STUDIO_SECRET` | 32 bytes, as hex |
| `AGENT_SEED` | 24 bytes |
| `CORE_DB_PASSWORD`, `AGENT_ADMIN_PASSWORD`, `DP_REDIS_PASSWORD`, `DP_MINIO_ROOT_PASSWORD`, `DP_PG_ADMIN_PASSWORD`, `DP_PGBOUNCER_PASSWORD` | 20 to 32 bytes |
| `DP_CA_B64` (the data server's public certificate) | stored after the data server has made it |

It is safe to run again: a secret that exists is **never** replaced (changing the master key or agent seed would lock projects out of their data). Untick `make_secrets` to enter them yourself.

**GitHub will not show a secret's value again.** The servers keep what they use (`/opt/pawabase/.env` on the API server). **Back up the master key and the agent seed from there** (`make plane-env-backup HOST=<api> SSH_USER=ubuntu`), and read the Studio secret from it when you add the plane to Cloud (`make agent-credentials` on the server).

### 3. The topology
Edit `deploy/topology.yml`: the cell code, hosts, URLs, `canary: true` on the first cell, `prerelease: true` on a staging cell. Check it:

```sh
pip install pyyaml
python3 deploy/lib/topology.py validate
python3 deploy/lib/topology.py matrix --tag v1.0.0     # who would get a tag, and in what order
```

### 4. Bootstrap the cell (Actions → "Bootstrap a cell")
Inputs: the cell, `both`, and the first tag. It sets up the data server, then the API server. The run summary shows `DP_CA_B64`: store it in the
`eu-1` environment and run the API part once more (or the tag deploy will say the secret is missing). For an API server you already built by hand,
the first deploy adopts its `.env`; its secrets in GitHub must equal the ones it already uses (the agent seed above all), or the guard refuses.

### 5. Finish the cell
On the API server: `docker compose exec agent python -m pawabase_server agent key create cloud` (shown once), then register the cell in Cloud:
`pawacloud planes:add eu-1 --name Frankfurt --region eu --url https://api-1... --agent-url https://agent-1... --prompt --check`.
Put Caddy in front as in `PAWABASE_DEPLOYMENT.md`, pointing at `127.0.0.1:<gateway_port>` (the edge); it never needs to know about blue or green.

## Shipping
- `git tag v1.4.0 && git push origin v1.4.0` (stable tags must be on `main`).
- `v1.4.0-rc.1` goes only to cells with `prerelease: true`.
- A release with a destructive migration: put `[destructive-migration]` in the tag message or commit. It is never rolled back automatically.
- Actions → Release → "Run workflow": redeploy or roll **back** by running an older tag; limit to some `cells`; `dry_run` runs the preflight only.
- Data server: Actions → "Data plane" (approval, backup first).

### By hand, without Actions
On the API server, in the plane's directory (the Makefile every deploy installs there):

```bash
cd /opt/pawabase
make deploy TAG=v1.4.0        # fetch the tag, build it here, blue/green switch; .env is kept
make rollback                 # the release that ran before this one
make history                  # what was deployed, when
make status                   # release, slot, containers, health
```

It needs a read-only deploy key for the repository behind the `github-pawabase` entry in `~/.ssh/config` (`ssh -T github-pawabase` must greet the
repository); `GIT_URL=…` points it elsewhere. `ARGS=--dry-run` stops after the preflight, and `WORKERS=` sets the gateway's worker count. Each run keeps its
bundle in `.deploy/incoming/manual-<tag>-<time>/`. A plane whose Makefile predates `make deploy` gets it from its first deploy of a release that has it.

## Moving a plane's data
`pawabase-server plane …` (wrapped by `make move-*` and `make project-*` in the plane's directory; `make help-move` prints the steps) moves a plane's
Postgres databases, its files, or one project's database to another self-hosted server while the plane keeps serving. Afterwards it rewrites the plane's `.env`
and redeploys the live release blue/green. Nothing on the old servers is deleted, so the way back is the `.env.before-…` backup that each switch leaves.

Credentials go in `.move.env` in the plane's directory (`chmod 600`; `MOVE_ENV=` names another file), never on the command line:

```bash
PLANE_FROM_ADMIN_URL=postgres://pawabase_admin:…@10.0.0.10:5432/postgres   # a superuser on the old Postgres, direct, not PgBouncer
PLANE_TO_ADMIN_URL=postgres://pawabase_admin:…@10.0.0.20:5432/postgres     # a superuser on the new Postgres, direct
# PLANE_REACH_URL=…   how the NEW Postgres reaches the old one, if not at PLANE_FROM_ADMIN_URL's address
PLANE_TO_S3_ENDPOINT=http://10.0.0.20:9000                                  # a storage move
PLANE_TO_S3_ACCESS_KEY=…
PLANE_TO_S3_SECRET_KEY=…
# PLANE_TO_APP_URL=postgres://role:…@host:6432/db   a project move (optional) or a new project's own database
```

**Databases** move by logical replication: the schema is copied with `pg_dump`, then the new server follows every change on the old one.
1. The old Postgres needs `wal_level=logical`. Data servers deployed from now on have it (`deploy/data-plane/docker-compose.yml`). An older one needs
   that line and one restart of Postgres, which takes a few seconds. `make move-db-check` says whether it is set.
2. `make move-db-check` checks both servers: versions, superuser, replication slots, and pgvector on the new one.
3. `make move-db-start` copies the roles (with their passwords; roles the new server already has are kept as they are) and each database's schema, then starts replication.
4. `make move-db-status` repeats until every database is `following`. A table or column added during the move shows as drift: run `make move-db-refresh`.
5. `make move-db-switch [PORTS="5432:5432 6432:6432"]` refuses unless the copy is caught up. It then:
   - moves the sequences 1000 past the old server's values
   - points every database address in `.env` that named the old host at the new one (Redis and storage stay as they are)
   - redeploys the live release, restoring `.env` if that fails
   - repoints the project databases stored with the plane
   - waits until no changes are still arriving, then removes the replication.

   Writes that land on the old server during the blue/green switch still reach the new one, because replication stops only after that.
6. Update `deploy/topology.yml` to the new host.

`make move-db-abort` gives up a move before the switch: it removes the replication and drops the copies on the new server.

**Files**: `make move-storage-check`, then `make move-storage-sync` as often as you like (each run copies only new or changed objects, keeping content
types). `make move-storage-switch` syncs, points `.env` at the new S3 server, redeploys, syncs again to catch the uploads made during the switch, and verifies.
Objects deleted from the old server during the move are reported, not deleted.

**One project** gets its own database on another server, and its binding is repointed without a deploy:
`make project-db-where PROJECT=shop`, `project-db-start`, `project-db-status`, `project-db-switch` (or `project-db-abort`). A project that shares a
database with others moves only its own schemas, into a database named after it. Set `PLANE_TO_APP_URL` when its role on the new server differs.
`make project-new NAME="Acme" SLUG=acme` makes a new project whose data lives at `PLANE_TO_APP_URL`.

The image includes `pg_dump`, `pg_restore` and `pg_dumpall` 16. Run the commands from the plane's directory; they run inside the live agent container.

## Tests
`deploy/tests/run.sh` (needs Docker and `sshpass`): 70 checks over a local registry (the older image-pull mode), two fake API servers reached over SSH with a password, and a stand-in image. It covers
the topology and rollout planning, first deploy and upgrade, an unhealthy release rolling back, dry run, preflight refusal, the secret and
the rule that the server's `.env` is never replaced (`tests/envkeep.sh` checks it without Docker), a destructive release, two deploys at once, independent cells, and the data-server render and dry run.
What it cannot cover: a real Postgres/MinIO/Redis behind a real PgBouncer, systemd and iptables on a data server, Cloudflare, and GitHub itself
(the workflows pass `actionlint` and their steps call the tested scripts). Run **Bootstrap with dry_run** and a **Release dry run** on your first
cell before relying on them.
