# Deploy a plane: the short version

You need, once:
- **Two Ubuntu servers** (one for the API, one for the data), and **SSH access to both from this computer with your key**, as a user that has `sudo` (on most clouds that is `ubuntu`, with the key you chose when creating the server). Test: `ssh ubuntu@<API IP>` works without a password.
- **The API server reachable from the internet**, ports 22, 80 and 443 open. The data server only needs to be reachable *from the API server* (and from you, on 22).
- For HTTPS: two DNS records (A) pointing at the API server's public IP, for example `ng-lagos-1.example.com` and `agent-ng-lagos-1.example.com`.

## 1. Say where things are

Edit [`deploy/topology.yml`](topology.yml): the API server's IP, the data server's address, your login, and the two web addresses. It has comments; there are about six lines to change.

## 2. Data plane first

```bash
make data-plane
```

It installs Docker on the data server, makes all the passwords (kept in `deploy/.secrets/<cell>.env` on this computer), starts Postgres, PgBouncer, MinIO and Redis, locks the database ports so only the API server can connect, and saves the server's certificate.

## 3. Then the API plane

```bash
make api-plane
```

It installs Docker and git on the API server, **fetches the git tag from GitHub and builds it there** (no image registry), starts the plane (gateway, worker, scheduler, agent), waits until it is healthy, and checks it can reach the data plane. If the repository is private it needs a read-only token: set `APP_ID` and `APP_PRIVATE_KEY_FILE` (your GitHub App) for a one-hour token, or `GIT_TOKEN`; otherwise it falls back to your `gh` login. The tag defaults to your newest stable tag (`--tag`/`TAG=` to choose).

## 4. HTTPS

```bash
make api-https
```

Caddy gets the certificates for the two web addresses. Or do all three at once next time with `make plane-up`.

## Check

```bash
make plane-health HOST=<API IP> SSH_USER=ubuntu       # gateway and agent answer
curl https://ng-lagos-1.example.com/health/ready
```

## Keep safe

`deploy/.secrets/<cell>.env` holds the master key and the agent seed. **Copy it to a password manager now.** If it is lost, projects' data cannot be opened. It is git-ignored.

## Every command is safe to run again

Nothing is replaced that already exists, passwords are never regenerated, and a failed step can simply be run again. Add `DRY=1` to see what a step would do without changing anything (`make data-plane DRY=1`).

## Later

Releasing new versions by pushing a tag (GitHub Actions), blue/green switching, backups, Cloud and billing are in [`DEPLOY_RUNBOOK.md`](../../DEPLOY_RUNBOOK.md). You do not need any of it for the first deployment.
