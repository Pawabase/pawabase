#!/bin/bash
# First start: make this instance's secrets and keys and its database; every start: run everything. All of it lives in /data (mount a volume there).
set -euo pipefail
exec 2>&1
# if anything stops the start, say which line and why: a platform's log then shows the cause, not just an exit code
trap 'rc=$?; echo "pawabase: start failed (exit $rc) at line $LINENO: $BASH_COMMAND" >&2' ERR
echo "pawabase: starting as uid=$(id -u) on $(uname -m)"
for d in /data /etc/hosts; do [ -w "$d" ] && echo "pawabase: $d is writable" || echo "pawabase: $d is NOT writable"; done
PY=/srv/apps/control/.venv/bin/python
ENVF=/data/.env
GIVEN_OFF="${PAWABASE_OFF:-}"
mkdir -p /data/pg /data/redis /data/files /data/storage /data/logs /front-logs /var/log/postgresql /etc/traefik/dynamic
# the services find each other by name; here they are all on this machine
grep -q " idhub " /etc/hosts 2>/dev/null || echo "127.0.0.1 db cache idhub tablo storage_api realtime flowrun mail functions control logs gateway " >> /etc/hosts

if [ ! -s "$ENVF" ]; then
  echo "first start: making this instance's secrets and keys"
  $PY /aio/bin/setup.py >/dev/null
elif ! { grep -q '^MAIL_SERVICE_KEY=.' "$ENVF" && grep -q '^FUNCTIONS_SERVICE_KEY=.' "$ENVF"; } && grep -q '^EDGE_SEED=.' "$ENVF" && [ -w "$ENVF" ]; then
  echo "adding the keys of the services that are new in this version"
  $PY /aio/bin/setup.py >/dev/null
fi
# ADMIN_PASSWORD chooses the Studio password (otherwise the generated ADMIN_TOKEN in /data/.env is it)
if [ -n "${ADMIN_PASSWORD:-}" ]; then
  grep -v '^ADMIN_TOKEN=' "$ENVF" > "$ENVF.new" || true; echo "ADMIN_TOKEN=$ADMIN_PASSWORD" >> "$ENVF.new"; mv "$ENVF.new" "$ENVF"; chmod 600 "$ENVF"
fi
set -a; . "$ENVF"; set +a
# What is left out: what the container was given and what /data/.env says (Flowrun, in a new project), without what PAWABASE_ON asks for
# (docker run -e PAWABASE_ON=flowrun). A part whose key is not there was made by an older version of Pawabase Cloud, which keeps the seed.
PAWABASE_OFF="$GIVEN_OFF,${PAWABASE_OFF:-}"
[ -n "${MAIL_SERVICE_KEY:-}" ] || { echo "pawabase: no MAIL_SERVICE_KEY, so Mail is left out"; PAWABASE_OFF="$PAWABASE_OFF,mail"; }
[ -n "${FUNCTIONS_SERVICE_KEY:-}" ] || { echo "pawabase: no FUNCTIONS_SERVICE_KEY, so Functions is left out"; PAWABASE_OFF="$PAWABASE_OFF,functions"; }
PAWABASE_OFF="$(printf '%s' "$PAWABASE_OFF" | tr -d ' ' | awk -v RS=, -v on=",${PAWABASE_ON:-}," 'NF && !seen[$1]++ && !index(on, "," $1 ",") {printf "%s%s", sep, $1; sep=","}')"
export PAWABASE_OFF
. /aio/profile.sh

# A volume belongs to the engine that filled it: starting it on the other one would show an empty project. From SQLite to Postgres it can be moved.
. /aio/database.sh
if [ -d /data/sqlite ] && [ -n "$(ls -A /data/pg 2>/dev/null)" ]; then rm -rf /data/pg; mkdir -p /data/pg; fi   # a move that was cut short: the SQLite files are still the project
if [ "$PAWABASE_DB" = sqlite ] && [ -s /data/pg/PG_VERSION ]; then
  echo "pawabase: this volume holds a project on Postgres. Start it without PAWABASE_DB=sqlite, or use a new volume."; exit 1
elif [ "$PAWABASE_DB" = postgres ] && [ -d /data/sqlite ]; then
  if [ "${PAWABASE_MOVE:-}" != yes ]; then
    echo "pawabase: this volume holds a project on SQLite. Start it with PAWABASE_DB=sqlite, move it to Postgres with PAWABASE_MOVE=yes, or use a new volume."; exit 1
  fi
  chown -R redis:redis /data/redis
  if ! move_to_postgres; then   # nothing was changed: the project goes on as it was
    echo "pawabase: the project was not moved and starts on SQLite, as before. Why is above and in /data/move.json. It is tried again at the next start."
    PAWABASE_DB=sqlite; [ "$PAWABASE_SHARED" -le 1 ] || PAWABASE_SHARED=1; export PAWABASE_DB PAWABASE_SHARED
  fi
fi

chown -R redis:redis /data/redis
if [ "$PAWABASE_DB" = sqlite ]; then
  mkdir -p /data/sqlite; chmod 700 /data/sqlite
else
  if [ -s /data/pg/PG_VERSION ]; then own_postgres; else make_postgres; fi
  # every start, so a project made by an older version gets it too; Postgres is not running yet, hence --single (one statement a line)
  runuser -u postgres -- "$PGBIN/postgres" --single -D /data/pg postgres < /aio/db-roles.sql >/tmp/db-roles.log 2>&1 && ! grep -q ERROR /tmp/db-roles.log \
    || { echo "pawabase: could not set the database roles; Studio's SQL editor may not work"; tail -5 /tmp/db-roles.log; }
  MAIL_DB_PASSWORD="${MAIL_DB_PASSWORD:-}" sh /aio/db-mail.sh > /tmp/db-mail.sql; chown postgres /tmp/db-mail.sql; chmod 600 /tmp/db-mail.sql
  runuser -u postgres -- "$PGBIN/postgres" --single -D /data/pg pawabase < /tmp/db-mail.sql >/tmp/db-mail.log 2>&1 && ! grep -q ERROR /tmp/db-mail.log \
    || { echo "pawabase: could not make Mail's part of the database; Mail may not work"; grep ERROR /tmp/db-mail.log | tail -5; }
  rm -f /tmp/db-mail.sql
fi
# leave out the parts PAWABASE_OFF names
WITHOUT="$PAWABASE_OFF"
[ "$PAWABASE_DB" = sqlite ] && WITHOUT="$WITHOUT,db"
[ "$PAWABASE_SHARED" -gt 0 ] && WITHOUT="$WITHOUT,idhub,tablo,storage_api,realtime,flowrun,mail,control,logs$([ "$PAWABASE_SHARED" -gt 1 ] || echo ,functions)" || WITHOUT="$WITHOUT,services"
awk -v off=",${WITHOUT}," '/^\[/{name=$0; gsub(/^\[program:|\]$/, "", name); skip=index(off, "," name ",") > 0} !skip' /aio/supervisord.conf > /tmp/supervisord.conf
exec /usr/bin/supervisord -n -c /tmp/supervisord.conf
