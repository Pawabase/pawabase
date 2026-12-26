# Sourced by entrypoint.sh: making this container's Postgres, and moving a project from SQLite files into it.

own_postgres() { chown -R postgres:postgres /data/pg /var/log/postgresql && chmod 700 /data/pg; }

make_postgres() {
  echo "first start: making the database"
  local pwf   # every step says "or stop": errexit does not reach in here when the caller asks whether it worked
  mkdir -p /data/pg && own_postgres && pwf=$(mktemp) && printf '%s' "$POSTGRES_PASSWORD" > "$pwf" && chown postgres "$pwf" || return 1
  runuser -u postgres -- "$PGBIN/initdb" -D /data/pg -U postgres --auth-local=trust --auth-host=scram-sha-256 --pwfile="$pwf" >/dev/null || return 1
  rm -f "$pwf"
  runuser -u postgres -- "$PGBIN/pg_ctl" -D /data/pg -o "-p 24583 -c listen_addresses='' -c unix_socket_directories=/tmp" -w start >/dev/null || return 1
  PGHOST=/tmp POSTGRES_USER=postgres PGPORT=24583 STUDIO_DB_PASSWORD="${STUDIO_DB_PASSWORD:-$POSTGRES_PASSWORD}" runuser -u postgres --preserve-environment -- /aio/db-init.sh || return 1
  runuser -u postgres -- "$PGBIN/pg_ctl" -D /data/pg -m fast -w stop >/dev/null
}

mail_schema() {   # Mail's role and schema; $1: where psql finds the running Postgres
  MAIL_DB_PASSWORD="${MAIL_DB_PASSWORD:-}" sh /aio/db-mail.sh | PGPASSWORD="$POSTGRES_PASSWORD" runuser -u postgres --preserve-environment -- "$PGBIN/psql" -q -v ON_ERROR_STOP=1 -h "$1" -p 24583 -U postgres -d pawabase
}

# The services make their tables in an empty Postgres, stop, and the rows are copied in and compared (tablo.database.move). They start on a Redis of
# their own meanwhile: on the project's, they would take its waiting events and find nothing they are about.
# /data/sqlite is only read, and set aside once Postgres has everything. Any failure throws the new Postgres away.
move_to_postgres() {
  local began=$SECONDS work=/tmp/move report ok=""
  echo "pawabase: moving this project from SQLite to Postgres"
  rm -rf /data/pg "$work"; mkdir -p "$work/redis"; chown redis:redis "$work/redis"
  if _move_steps "$work"; then ok=yes; fi
  _move_stop "$work"
  report=$(tail -1 "$work/report" 2>/dev/null); case "$report" in "{"*) ;; *) report='{"ok": false, "error": "The new database could not be started."}' ;; esac
  printf '%s\n' "$report" > /data/move.json
  if [ -z "$ok" ]; then
    rm -rf /data/pg; mkdir -p /data/pg; echo "pawabase: $report"; return 1
  fi
  KEPT="/data/sqlite.before-$(date -u +%Y%m%d-%H%M%S)"
  mv /data/sqlite "$KEPT"
  echo "pawabase: moved in $((SECONDS - began)) s. The SQLite files are in $KEPT: delete them when you are sure."
}

_move_steps() {
  local work=$1 port off
  make_postgres || return 1
  runuser -u postgres -- "$PGBIN/pg_ctl" -D /data/pg -l "$work/../move-postgres.log" -o "-p 24583 -c listen_addresses=127.0.0.1 -c max_connections=200" -w start >/dev/null || return 1
  mail_schema 127.0.0.1 >/dev/null || return 1
  (umask 077; printf 'requirepass "%s"\n' "$REDIS_PASSWORD" > "$work/redis.conf"); chown redis:redis "$work/redis.conf"
  runuser -u redis -- redis-server "$work/redis.conf" --port 22917 --bind 127.0.0.1 --save "" --appendonly no --dir "$work/redis" >/dev/null & echo $! >> "$work/pids"
  off=",${PAWABASE_OFF},"
  PAWABASE_OFF="${PAWABASE_OFF:+$PAWABASE_OFF,}functions" PAWABASE_SHARED=1 setsid /aio/service.sh services > "$work/services.log" 2>&1 & echo $! >> "$work/pids"
  for port in 38471:idhub 29653:tablo 35219:storage_api 41827:realtime 46093:flowrun 33917:mail 31748:control 44219:logs; do
    case "$off" in *",${port#*:},"*) continue ;; esac
    if ! curl -fsS -o /dev/null --retry 90 --retry-delay 1 --retry-all-errors -m 5 "http://127.0.0.1:${port%:*}/healthz" 2>/dev/null; then
      echo "pawabase: ${port#*:} did not start on the new database"; tail -40 "$work/services.log"; return 1
    fi
  done
  _move_services_stop "$work"
  (cd /srv/apps/tablo && MOVE_TO="postgres://postgres:$POSTGRES_PASSWORD@127.0.0.1:24583/pawabase" MOVE_TABLO="postgres://tablo:$TABLO_DB_PASSWORD@127.0.0.1:24583/pawabase" \
    .venv/bin/python -m tablo.database.move copy --from /data/sqlite) > "$work/report" 2> >(tail -20 >&2)
}

_move_services_stop() {   # the last one started, and everything it started
  local pid; pid=$(tail -1 "$1/pids"); kill -TERM -- "-$pid" 2>/dev/null || true
  for _ in $(seq 30); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
  kill -KILL -- "-$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true
}

_move_stop() {
  local pid
  [ ! -s "$1/pids" ] || for pid in $(tac "$1/pids"); do kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; done
  [ ! -s /data/pg/postmaster.pid ] || runuser -u postgres -- "$PGBIN/pg_ctl" -D /data/pg -m fast -w stop >/dev/null || true
}
