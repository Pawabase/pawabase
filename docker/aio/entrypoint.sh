#!/bin/bash
# First start: make this instance's secrets and keys and its database; every start: run everything. All of it lives in /data (mount a volume there).
set -euo pipefail
exec 2>&1
# if anything stops the start, say which line and why: a platform's log then shows the cause, not just an exit code
trap 'rc=$?; echo "pawabase: start failed (exit $rc) at line $LINENO: $BASH_COMMAND" >&2' ERR
echo "pawabase: starting as uid=$(id -u) on $(uname -m)"
. /aio/profile.sh
for d in /data /etc/hosts; do [ -w "$d" ] && echo "pawabase: $d is writable" || echo "pawabase: $d is NOT writable"; done
PY=/srv/apps/control/.venv/bin/python
ENVF=/data/.env
mkdir -p /data/pg /data/redis /data/files /data/storage /data/logs /front-logs /var/log/postgresql /etc/traefik/dynamic
# the services find each other by name; here they are all on this machine
grep -q " idhub " /etc/hosts 2>/dev/null || echo "127.0.0.1 db cache idhub tablo storage_api realtime flowrun control logs gateway " >> /etc/hosts

if [ ! -s "$ENVF" ]; then
  echo "first start: making this instance's secrets and keys"
  $PY /aio/bin/setup.py >/dev/null
fi
# ADMIN_PASSWORD chooses the Studio password (otherwise the generated ADMIN_TOKEN in /data/.env is it)
if [ -n "${ADMIN_PASSWORD:-}" ]; then
  grep -v '^ADMIN_TOKEN=' "$ENVF" > "$ENVF.new" || true; echo "ADMIN_TOKEN=$ADMIN_PASSWORD" >> "$ENVF.new"; mv "$ENVF.new" "$ENVF"; chmod 600 "$ENVF"
fi
set -a; . "$ENVF"; set +a

# a volume belongs to the engine that filled it: starting it on the other one would show an empty project
if [ "$PAWABASE_DB" = sqlite ] && [ -s /data/pg/PG_VERSION ]; then
  echo "pawabase: this volume holds a project on Postgres. Start it without PAWABASE_DB=sqlite, or use a new volume."; exit 1
elif [ "$PAWABASE_DB" = postgres ] && [ -d /data/sqlite ]; then
  echo "pawabase: this volume holds a project on SQLite. Start it with PAWABASE_DB=sqlite, or use a new volume."; exit 1
fi

chown -R redis:redis /data/redis
if [ "$PAWABASE_DB" = sqlite ]; then
  mkdir -p /data/sqlite; chmod 700 /data/sqlite
else
  chown -R postgres:postgres /data/pg /var/log/postgresql
  chmod 700 /data/pg
  if [ ! -s /data/pg/PG_VERSION ]; then
    echo "first start: making the database"
    PWF=$(mktemp); printf '%s' "$POSTGRES_PASSWORD" > "$PWF"; chown postgres "$PWF"
    runuser -u postgres -- "$PGBIN/initdb" -D /data/pg -U postgres --auth-local=trust --auth-host=scram-sha-256 --pwfile="$PWF" >/dev/null
    rm -f "$PWF"
    runuser -u postgres -- "$PGBIN/pg_ctl" -D /data/pg -o "-p 24583 -c listen_addresses='' -c unix_socket_directories=/tmp" -w start >/dev/null
    PGHOST=/tmp POSTGRES_USER=postgres PGPORT=24583 STUDIO_DB_PASSWORD="${STUDIO_DB_PASSWORD:-$POSTGRES_PASSWORD}" runuser -u postgres --preserve-environment -- /aio/db-init.sh
    runuser -u postgres -- "$PGBIN/pg_ctl" -D /data/pg -m fast -w stop >/dev/null
  fi
  # every start, so a project made by an older version gets it too; Postgres is not running yet, hence --single (one statement a line)
  runuser -u postgres -- "$PGBIN/postgres" --single -D /data/pg postgres < /aio/db-roles.sql >/tmp/db-roles.log 2>&1 && ! grep -q ERROR /tmp/db-roles.log \
    || { echo "pawabase: could not set the database roles; Studio's SQL editor may not work"; tail -5 /tmp/db-roles.log; }
fi
# leave out the parts PAWABASE_OFF names
WITHOUT="$PAWABASE_OFF"
[ "$PAWABASE_DB" = sqlite ] && WITHOUT="$WITHOUT,db"
[ "$PAWABASE_SHARED" -gt 0 ] && WITHOUT="$WITHOUT,idhub,tablo,storage_api,realtime,flowrun,control,logs" || WITHOUT="$WITHOUT,services"
awk -v off=",${WITHOUT}," '/^\[/{name=$0; gsub(/^\[program:|\]$/, "", name); skip=index(off, "," name ",") > 0} !skip' /aio/supervisord.conf > /tmp/supervisord.conf
exec /usr/bin/supervisord -n -c /tmp/supervisord.conf
