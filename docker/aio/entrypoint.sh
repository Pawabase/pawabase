#!/bin/bash
# First start: make this instance's secrets and keys and its database; every start: run everything. All of it lives in /data (mount a volume there).
set -euo pipefail
PY=/srv/apps/control/.venv/bin/python
ENVF=/data/.env
mkdir -p /data/pg /data/redis /data/files /data/storage /data/logs /front-logs /var/log/postgresql /etc/traefik/dynamic
# the services find each other by name; here they are all on this machine
echo "127.0.0.1 db cache idhub tablo storage_api realtime flowrun control logs gateway" >> /etc/hosts

if [ ! -s "$ENVF" ]; then
  echo "first start: making this instance's secrets and keys"
  $PY /aio/bin/setup.py >/dev/null
fi
set -a; . "$ENVF"; set +a

chown -R postgres:postgres /data/pg /var/log/postgresql
chown -R redis:redis /data/redis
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
exec /usr/bin/supervisord -n -c /aio/supervisord.conf
