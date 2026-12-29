#!/bin/bash
# The start of pawabase/pawabase. With DATABASE_URL, only Pawabase runs, against that database.
# Without it, Postgres is started beside it, with its data in $DATA/postgres.
set -euo pipefail
umask 077

DATA=${DATA:-/data}
[ "${1:-}" != version ] || exec pawabase version
# 'health' also reads the settings, so it is given what the running server was given
if [ "${1:-}" = health ] && [ -z "${DATABASE_URL:-}" ]; then
  [ -n "${PAWABASE_SECRET:-}" ] || PAWABASE_SECRET=$(cat "$DATA/.secret")
  PAWABASE_SECRET="$PAWABASE_SECRET" DATABASE_URL=postgres://127.0.0.1/pawabase exec pawabase health
fi
[ -z "${DATABASE_URL:-}" ] || exec pawabase "$@"
[ "$#" -eq 0 ] || [ "$1" = serve ] || { echo "pawabase-start: there is no command \"$1\": serve, health or version" >&2; exit 2; }

PGDATA="$DATA/postgres"
BIN=/usr/lib/postgresql/16/bin

word() { (LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom || true) | head -c "$1"; }
keep() {  # keep FILE LENGTH: the value in FILE, made the first time
  [ -s "$1" ] || { word "$2" > "$1.new" && mv "$1.new" "$1"; }
  cat "$1"
}

password=$(keep "$DATA/.postgres-password" 40)
if [ -z "${PAWABASE_SECRET:-}" ]; then
  [ -s "$DATA/.secret" ] || echo "pawabase-start: no PAWABASE_SECRET given; made one in $DATA/.secret. Keep a copy of it."
  PAWABASE_SECRET=$(keep "$DATA/.secret" 64)
  export PAWABASE_SECRET
fi

if [ ! -s "$PGDATA/PG_VERSION" ]; then
  echo "pawabase-start: making the database"
  # made beside and then moved, so a start that was cut short leaves nothing half done
  rm -rf "$PGDATA.new"
  "$BIN/initdb" -D "$PGDATA.new" -U postgres --encoding=UTF8 --locale=C.UTF-8 \
    --auth=scram-sha-256 --pwfile="$DATA/.postgres-password" >/dev/null
  rm -rf "$PGDATA"
  mv "$PGDATA.new" "$PGDATA"
elif [ "$(cat "$PGDATA/PG_VERSION")" != 16 ]; then
  echo "pawabase-start: $PGDATA was made by Postgres $(cat "$PGDATA/PG_VERSION"); this image has 16. Nothing was changed." >&2
  exit 1
fi

export PGPASSWORD="$password" PGHOST=127.0.0.1 PGUSER=postgres
postgres_pid='' pawabase_pid=''
stop() {
  trap - TERM INT
  if [ -n "$pawabase_pid" ]; then kill -TERM "$pawabase_pid" 2>/dev/null || true; wait "$pawabase_pid" 2>/dev/null || true; fi
  # INT is Postgres' fast shutdown: end the connections, write everything, stop
  if [ -n "$postgres_pid" ]; then kill -INT "$postgres_pid" 2>/dev/null || true; wait "$postgres_pid" 2>/dev/null || true; fi
}
trap 'stop; exit 0' TERM INT

"$BIN/postgres" -D "$PGDATA" -c listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp \
  -c max_connections="${PG_MAX_CONNECTIONS:-60}" -c shared_buffers="${PG_SHARED_BUFFERS:-128MB}" &
postgres_pid=$!
for _ in $(seq 1 120); do
  "$BIN/pg_isready" -q && break
  kill -0 "$postgres_pid" 2>/dev/null || { echo "pawabase-start: Postgres did not start" >&2; exit 1; }
  sleep 0.5
done
"$BIN/pg_isready" -q || { echo "pawabase-start: Postgres did not answer in time" >&2; stop; exit 1; }
[ "$("$BIN/psql" -d postgres -Atc "select 1 from pg_database where datname = 'pawabase'")" = 1 ] ||
  "$BIN/createdb" pawabase

DATABASE_URL="postgres://postgres:$password@127.0.0.1:5432/pawabase" pawabase &
pawabase_pid=$!

# if either one ends, end the other, so the container is started again as a whole
status=0
wait -n "$postgres_pid" "$pawabase_pid" || status=$?
stop
exit "$status"
