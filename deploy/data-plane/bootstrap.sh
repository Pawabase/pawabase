#!/usr/bin/env bash
# Runs ON a cell's data server, started over SSH by deploy/bin/bootstrap-data.sh. Idempotent: running it again changes nothing that is right.
#
#   bootstrap.sh --dir /opt/pawabase-data --bundle PATH [--apply-config-only] [--dry-run]
#
# The bundle has the data-plane files (docker-compose.yml, firewall.sh, init/, minio/, the .service), the rendered .env and allowed-sources.txt.
# It never deletes data and never recreates a database or role that exists.
set -Eeuo pipefail

DIR=/opt/pawabase-data BUNDLE="" CONFIG_ONLY=0 DRY_RUN=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dir) DIR=$2; shift 2 ;;
    --bundle) BUNDLE=$2; shift 2 ;;
    --apply-config-only) CONFIG_ONLY=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 4 ;;
  esac
done
[ -d "$BUNDLE" ] || { echo "--bundle is required" >&2; exit 4; }
log() { printf '[%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
run() { if [ "$DRY_RUN" = 1 ]; then log "would run: $*"; else "$@"; fi; }
# shellcheck disable=SC1091
set -a; . "$BUNDLE/.env"; set +a

compose() { docker compose -p pawabase-data --project-directory "$DIR" -f "$DIR/docker-compose.yml" --env-file "$DIR/.env" "$@"; }
# shellcheck disable=SC2120
psql_admin() { compose exec -T postgres psql -v ON_ERROR_STOP=1 -U pawabase_admin -d postgres "$@"; }

log "installing files into $DIR"
run mkdir -p "$DIR/certs" "$DIR/backups"
for f in docker-compose.yml firewall.sh; do run install -m 755 "$BUNDLE/$f" "$DIR/$f"; done
run cp -r "$BUNDLE/init" "$BUNDLE/minio" "$DIR/"
run install -m 600 "$BUNDLE/.env" "$DIR/.env"
run install -m 644 "$BUNDLE/allowed-sources.txt" "$DIR/allowed-sources.txt"
if [ "$DRY_RUN" = 1 ]; then sed "s|@DIR@|$DIR|" "$BUNDLE/pawabase-dataplane-fw.service" >/dev/null; else sed "s|@DIR@|$DIR|" "$BUNDLE/pawabase-dataplane-fw.service" | sudo tee /etc/systemd/system/pawabase-dataplane-fw.service >/dev/null; fi

if [ ! -f "$DIR/certs/server.crt" ]; then
  log "creating the PgBouncer certificate for $DATA_PLANE_CERT_NAME"
  san="DNS:$DATA_PLANE_CERT_NAME"; printf '%s' "$DATA_PLANE_CERT_NAME" | grep -Eq '^[0-9.]+$|:' && san="IP:$DATA_PLANE_CERT_NAME"
  run openssl req -x509 -newkey rsa:3072 -nodes -days 3650 -keyout "$DIR/certs/server.key" -out "$DIR/certs/server.crt" -subj /CN=pawabase-data -addext "subjectAltName=$san"
fi
# PgBouncer runs as uid 70 inside its container and must be able to read the key. Done on every run, not only when the certificate is made, so a run that stopped
# half way is repaired by the next one. (The mode is set first: once the file belongs to uid 70 this user can no longer change it.)
if [ -f "$DIR/certs/server.key" ]; then run sudo chmod 600 "$DIR/certs/server.key"; run sudo chown 70:70 "$DIR/certs/server.key"; fi

log "starting the data plane"
run compose up -d --build
log "turning the firewall on (only the addresses in allowed-sources.txt may reach the data ports)"
run sudo systemctl daemon-reload
run sudo systemctl enable --now pawabase-dataplane-fw
run sudo systemctl restart pawabase-dataplane-fw
[ "$CONFIG_ONLY" = 1 ] && { log "config applied"; exit 0; }
[ "$DRY_RUN" = 1 ] && { log "dry run: stopping before the database setup"; exit 0; }

log "waiting for Postgres"
for _ in $(seq 1 60); do compose exec -T postgres pg_isready -U pawabase_admin -d postgres >/dev/null 2>&1 && break; sleep 2; done
compose exec -T postgres pg_isready -U pawabase_admin -d postgres >/dev/null || { echo "Postgres did not become ready" >&2; exit 1; }

log "the runtime's own role and database, and the agent's administrator role (created only if missing)"
psql_admin <<SQL
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', '$DATA_PLANE_CORE_ROLE', '$DATA_PLANE_CORE_PASSWORD') WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$DATA_PLANE_CORE_ROLE') \gexec
SELECT format('ALTER ROLE %I PASSWORD %L', '$DATA_PLANE_CORE_ROLE', '$DATA_PLANE_CORE_PASSWORD') \gexec
SELECT format('CREATE DATABASE %I OWNER %I', '$DATA_PLANE_CORE_DATABASE', '$DATA_PLANE_CORE_ROLE') WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = '$DATA_PLANE_CORE_DATABASE') \gexec
REVOKE ALL ON DATABASE $DATA_PLANE_CORE_DATABASE FROM PUBLIC;
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L CREATEROLE CREATEDB', '$DATA_PLANE_AGENT_ROLE', '$DATA_PLANE_AGENT_PASSWORD') WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$DATA_PLANE_AGENT_ROLE') \gexec
SELECT format('ALTER ROLE %I PASSWORD %L', '$DATA_PLANE_AGENT_ROLE', '$DATA_PLANE_AGENT_PASSWORD') \gexec
-- the init script took CONNECT on the \`postgres\` database away from everyone but PgBouncer; the agent's administrator role works through that database
GRANT CONNECT ON DATABASE postgres TO $DATA_PLANE_AGENT_ROLE;
-- Postgres 16: a CREATEROLE role may create roles but cannot hand a database to them (CREATE DATABASE ... OWNER) unless it can also SET ROLE to them.
-- New project roles get that automatically with this setting; roles the agent made before it was set (p_*) are granted it here.
SELECT format('ALTER ROLE %I SET createrole_self_grant = %L', '$DATA_PLANE_AGENT_ROLE', 'set, inherit') \gexec
SELECT format('GRANT %I TO %I WITH SET TRUE, INHERIT TRUE', rolname, '$DATA_PLANE_AGENT_ROLE') FROM pg_roles WHERE rolname LIKE 'p\_%' \gexec
SQL
# Only a superuser can create the vector extension, and the agent's role is not one. Every database the agent makes is copied from template1, so
# the extension is put there once, here (best effort: a Postgres built without pgvector just has no vector search).
compose exec -T postgres psql -v ON_ERROR_STOP=1 -U pawabase_admin -d template1 -c "CREATE EXTENSION IF NOT EXISTS vector" >/dev/null 2>&1 || log "pgvector is not available in this Postgres: vector search will be off"

log "the runtime's default bucket (created only if missing)"
compose exec -T minio mc alias set local http://127.0.0.1:9000 "$DATA_PLANE_MINIO_ROOT_USER" "$DATA_PLANE_MINIO_ROOT_PASSWORD" >/dev/null
compose exec -T minio mc mb --ignore-existing "local/$DATA_PLANE_CORE_BUCKET" >/dev/null

log "done. The API servers trust this certificate; store it as the cell's DP_CA_B64 secret (it is public):"
printf 'DP_CA_B64=%s\n' "$(base64 < "$DIR/certs/server.crt" | tr -d '\n')"
