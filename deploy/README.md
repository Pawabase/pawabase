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
2. **Guards on `.env`:** it will not change `PAWABASE_AGENT_SECRET_SEED`, `PAWABASE_MASTER_KEY`, `PAWABASE_JWT_MASTER_SECRET` or
   `PAWABASE_INTERNAL_SECRET` on a plane that already has them (they derive or encrypt what projects hold), and it will not overwrite a `.env`
   someone edited by hand. Messages name the keys, never the values. The first deploy to a plane built by hand adopts its `.env`, keeping a copy.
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

### 1. The repository
- Nothing is pushed to or pulled from a container registry. The server fetches the tag with git; for a private repository it needs the GitHub App (section 2b), whose read-only token is handed to the server for that fetch only.
- Settings → Environments: for **each cell** create two environments, `eu-1` (the API side) and `eu-1-data` (the data side). Put **required
  reviewers** on `eu-1-data`.

### 2. Per cell: the server login and secrets
The workflow logs in over SSH with a **password**, kept as a GitHub environment secret (never in the repo). Use a non-root `deploy` user in the
`docker` group, never your provider's root login, and pin the server's host key so a fake server cannot collect the password:

```sh
# on each server, once
adduser deploy && usermod -aG docker deploy && passwd deploy      # the password you put in SSH_PASSWORD
# sshd must allow passwords for it: PasswordAuthentication yes (or a Match User deploy block)
# from your machine
ssh-keyscan -H api-1.example.com  > known_hosts_api
ssh-keyscan -H data-1.example.com > known_hosts_data
```

Use a long random password (`openssl rand -base64 24`) and restrict SSH to GitHub's runner ranges or to a firewall rule you manage if you can.
The runner passes it to `sshpass` through an environment variable, so it never appears in a command line or log.

**What you enter by hand** is only what a person knows, in two empty GitHub Environments (`eu-1` and `eu-1-data`, with required reviewers on the data one):

| Environment | Secret | |
|---|---|---|
| `eu-1` | `SSH_PASSWORD`, `SSH_KNOWN_HOSTS` | the `deploy` user's password on the API server, and `known_hosts_api` (whole file contents) |
| `eu-1-data` | `DATA_SSH_PASSWORD`, `DATA_SSH_KNOWN_HOSTS` | the same for the data server |
| either | `MAIL_*` | optional |

**Everything else is made by the pipeline.** The Bootstrap workflow's first job (`deploy/bin/generate-secrets.sh`) creates the random values and stores them as environment secrets through the GitHub App, so nobody types, sees or copies them:

| Made for | Secrets | Size |
|---|---|---|
| `eu-1` only | `PLANE_INTERNAL_SECRET`, `PLANE_JWT_SECRET`, `PLANE_MASTER_KEY`, `STUDIO_SECRET`, `AGENT_SEED` | 32 bytes (`AGENT_SEED` 24), as hex |
| `eu-1` and `eu-1-data`, the **same value** in both | `CORE_DB_PASSWORD`, `AGENT_ADMIN_PASSWORD`, `DP_REDIS_PASSWORD`, `DP_MINIO_ROOT_PASSWORD` | 20 to 32 bytes, as hex |
| `eu-1-data` only | `DP_PG_ADMIN_PASSWORD`, `DP_PGBOUNCER_PASSWORD` | 32 bytes, as hex |
| `eu-1`, after the data server has made it | `DP_CA_B64` (its public certificate) | |

It is safe to run again: a secret that exists is **never** replaced (changing the master key or agent seed would lock projects out of their data). A value shared by the two servers is made once and written to both. If it exists in only one (GitHub never shows a value, so it cannot be copied), the job says which and stops. Untick `make_secrets` to enter them yourself instead.

**GitHub will not show a secret's value again.** The servers keep what they use: the `.env` on the API server (`/opt/pawabase/.env`) and the data server's. **Back up the master key and the agent seed from there** (`sudo grep -E 'MASTER_KEY|AGENT_SECRET_SEED' /opt/pawabase/.env`), and read the Studio secret from it when you add the plane to Cloud (`PAWABASE_STUDIO_API_SECRET`).

### 2b. Short-lived GitHub tokens from a GitHub App (instead of stored personal tokens)
The workflows can make their own token for each run from a GitHub App: it lasts an hour at most, is limited to this repository and to the permissions the step asks for, and is revoked when the job ends. Only the App's private key is stored.

1. GitHub → Settings → Developer settings → GitHub Apps → New. Repository permissions: **Contents** read & write (the release), **Secrets** read & write (the pipeline stores the secrets it makes), **Metadata** read. Untick webhooks. Install it on this repository only.
2. Generate a private key (a `.pem`). Add two **repository** secrets (the release job has no environment): `APP_ID` (the App's id) and `APP_PRIVATE_KEY` (the whole `.pem`, `BEGIN` and `END` lines included). A cell's environment may hold its own pair instead.
3. That is all: when both secrets exist, the Bootstrap workflow makes the cell's secrets (above), `release.yml` makes the GitHub release as the App, and each cell deploy makes a one-hour, read-only (`contents: read`) token and hands it to the server to fetch the tag. Without the secrets, a public repository still deploys (no token needed).

The generator is [`.github/actions/app-token/token.sh`](../.github/actions/app-token/token.sh) (a composite action wraps it). Use it from any step:

```yaml
- id: app
  uses: ./.github/actions/app-token
  with: { app-id: "${{ secrets.APP_ID }}", private-key: "${{ secrets.APP_PRIVATE_KEY }}", permissions: "contents=read", repositories: "pawabase" }
- run: gh api repos/${{ github.repository }}/releases
  env: { GH_TOKEN: "${{ steps.app.outputs.token }}" }
```

or by hand: `APP_ID=... APP_PRIVATE_KEY="$(cat app.pem)" REPOSITORY=owner/name .github/actions/app-token/token.sh` prints a token. Add a last step with `if: always()` running `token.sh revoke` (with `APP_TOKEN`) to invalidate it early. `test.sh` next to it runs in CI against a stand-in for GitHub's API with a real key.

Check the fetch on the first cell with **Actions → Release → Run workflow → dry_run**: the dry run fetches the tag and builds it before it stops, so a token problem or a build problem shows up there without changing anything. The token goes to git through `GIT_ASKPASS` from a file in the deploy bundle: it never appears in a command line, a URL or `.git/config`, and the file is deleted after the fetch.

### 2c. A data server with no public address
Set `data.ssh_via: api` and `data.ssh_host` to an address the API server can reach (its private IP or a name that resolves there). The bootstrap and data-plane workflows then connect to the API server first and carry the connection on to the data server (an SSH jump host, `ProxyCommand ... -W`). Two more secrets go in the **data** environment, because that job cannot see the API environment's: `JUMP_SSH_PASSWORD` (the API server's deploy password) and `JUMP_SSH_KNOWN_HOSTS`. Scan the data server's host key through the API server with the exact `ssh_host` string: `ssh deploy@<api> 'ssh-keyscan -H <ssh_host>'` → `DATA_SSH_KNOWN_HOSTS`. `deploy/tests/jump.sh` tests the hop in Docker, with a data server the client has no direct route to.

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

## Tests
`deploy/tests/run.sh` (needs Docker and `sshpass`): 70 checks over a local registry (the older image-pull mode), two fake API servers reached over SSH with a password, and a stand-in image. It covers
the topology and rollout planning, first deploy and upgrade, an unhealthy release rolling back, dry run, preflight refusal, the secret and
hand-edit guards, a destructive release, two deploys at once, independent cells, and the data-server render and dry run.
What it cannot cover: a real Postgres/MinIO/Redis behind a real PgBouncer, systemd and iptables on a data server, Cloudflare, and GitHub itself
(the workflows pass `actionlint` and their steps call the tested scripts). Run **Bootstrap with dry_run** and a **Release dry run** on your first
cell before relying on them.
