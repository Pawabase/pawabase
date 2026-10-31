# Run Pawabase with systemd

Run the Python application directly on a Linux host, without Docker. These units
use the same API, queue worker and singleton scheduler commands as production
Compose. PostgreSQL, Redis and S3-compatible storage must already be available;
these files do not install or manage those dependencies. This deploys the
Pawabase runtime, not the separate Pawabase Cloud customer backend or Studio UI.

## Install

Use a Linux host with systemd, Python 3.11+, Git, CA certificates and `uv`.
Run the commands from an administrator account with sudo access. Place a checkout
of this repository at `/opt/pawabase`, owned by your deployment administrator.
The service account only needs read and execute access to the checkout and its
virtual environment; keep code and dependencies unwritable by that account.

```sh
sudo useradd --system --user-group --home-dir /var/lib/pawabase --no-create-home --shell /usr/sbin/nologin pawabase
cd /opt/pawabase
uv sync --frozen --no-dev
sudo install -d -m 0750 /etc/pawabase
sudo install -m 0600 systemd/pawabase.env.example /etc/pawabase/pawabase.env
sudoedit /etc/pawabase/pawabase.env
sudo install -m 0644 systemd/*.service systemd/pawabase.target /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemd-analyze verify /etc/systemd/system/pawabase*.service /etc/systemd/system/pawabase.target
sudo systemctl enable --now pawabase.target
```

Skip `useradd` if the account already exists. `uv sync` installs the locked
production dependencies and the project into `/opt/pawabase/.venv`; no global
Python package install is needed. If using another installation path, edit
`WorkingDirectory`, `ExecStartPre`, `ExecStart` and `PAWABASE_CODE_PATH` before
installing. Choose a real directory outside `/home`, which the units hide.

Before starting, fill in all required database, Redis and S3 values and generate
three distinct secrets with `openssl rand -hex 32`. Set the public URLs, Studio
origin and optional Cloud agent values for this runtime. Keep the same credentials
across the API, workers and scheduler. The database named in
`PAWABASE_DATABASE_URL` must exist and its role must be able to run migrations.
`PAWABASE_DEFAULT_DATA_URL` should name the intended default project database if
one is used. Back up the master key alongside the database.

The environment file uses systemd syntax, not a shell script or Compose file:
write literal `KEY=value` assignments, without `export`, `${VARIABLE}` or command
substitutions. systemd reads the root-only file before switching to the service
account. Automatic `.env` loading is disabled with `SILLO_ENV_FILE=`.
For a private certificate authority, install it in the host's trust store or set
`SSL_CERT_FILE` to a readable PEM bundle; Docker's `PAWABASE_EXTRA_CA_B64`
entrypoint processing does not run here.

## Services and startup

| Unit | Role |
| --- | --- |
| `pawabase.target` | Start, stop or restart the runtime together |
| `pawabase-migrate.service` | Check configuration and apply schema migrations once per target start |
| `pawabase.service` | Public API on loopback port 8080; internal API on loopback port 8001 |
| `pawabase-worker@1.service` | Queue worker; additional numbered instances can be enabled |
| `pawabase-scheduler.service` | Scheduler; keep exactly one across the deployment |
| `pawabase-agent.service` | Agent service for Pawabase Cloud (makes and removes projects, reports metrics) on loopback port 8090; keep one per plane |

The API, workers and scheduler require a successful migration unit before they
start. A failed migration blocks them. The migration unit remains active after
success so restarting an individual process does not rerun migrations. Restarting
the target reruns migrations before the runtime processes. Migrations have a
five-minute timeout; adjust `TimeoutStartSec` for larger databases.

The worker and scheduler are external processes, so `serve` does not spawn
duplicates. Background services can start alongside the API after migrations;
they do not wait for HTTP readiness. Runtime processes restart after failure.
Logs go to the journal. `/var/lib/pawabase` is the writable state directory,
created and owned by systemd for the service account. The checkout is read-only
inside the services. All processes see the same trusted code at
`/opt/pawabase/code`.

Put a TLS reverse proxy in front of `127.0.0.1:8080` and allow WebSocket upgrades
for realtime. Keep port 8001 private. If an external load balancer needs direct
access, change `PAWABASE_HOST` and configure host firewall rules and
`PAWABASE_TRUSTED_PROXIES` for that topology.

## Operate

```sh
sudo systemctl status pawabase.service pawabase-worker@1.service pawabase-scheduler.service pawabase-agent.service
sudo journalctl -u pawabase.service -u pawabase-worker@1.service -u pawabase-scheduler.service -u pawabase-agent.service -f
curl --fail http://127.0.0.1:8080/health
curl --fail http://127.0.0.1:8080/health/ready
curl --fail http://127.0.0.1:8090/health            # the agent

# Add queue capacity; do not add another scheduler.
sudo systemctl enable --now pawabase-worker@2.service
sudo systemctl disable --now pawabase-worker@2.service

# Stop or start the whole runtime, including enabled worker instances.
sudo systemctl stop pawabase.target
sudo systemctl start pawabase.target
```

For an update, stop the target before replacing the checkout and dependencies.
Take a database backup, deploy the desired revision, then:

```sh
cd /opt/pawabase
uv sync --frozen --no-dev
# If unit files changed, install them again and run daemon-reload.
sudo systemctl start pawabase.target
sudo systemctl status pawabase-migrate.service pawabase.service
curl --fail http://127.0.0.1:8080/health/ready
```

After changing the environment file, use `sudo systemctl restart pawabase.target`
so every process loads the same values. After fixing a failed migration, restart
the target; inspect `journalctl -u pawabase-migrate.service` for the cause.
Do not run migration units concurrently on multiple hosts against the same
database. For a fleet, migrate on one host before starting the other hosts (and
adjust their units to use your centrally managed migration step).
