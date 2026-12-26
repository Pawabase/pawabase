#!/usr/bin/env bash
# Point in time recovery: every change of this project's database is kept in the store, so the project can go back to a moment.
#
#   recovery.sh on < settings      keeps the history from now on: RECOVERY_BUCKET, _PREFIX, _REGION, _DAYS and _ROLE_ARN. No key of the
#                                  store: the project's FILES_TOKEN is what it signs in with. Asked again with other settings, it goes on with those
#   recovery.sh off                stops, and forgets what is on this server. What is in the store is Cloud's to delete
#   recovery.sh status             two lines of JSON: what the project can go back to, and how the last restore went
#   recovery.sh restore <moment>   2026-12-26T10:00:00Z. Begins, and returns at once: it goes on by itself, also when the caller is gone
#   recovery.sh mend               after a restart of the server: a restore that was cut short is undone
#   recovery.sh up                 the container again, on this version
#
# It is one small container beside the project (apps/recovery), only on projects that have it on. The past is made next to the running project, which
# is then away while the two change places. Whatever fails, the project ends as it was. Uploaded files and request logs do not go back.
set -euo pipefail
cd /opt/pawabase
. docker/vm/lib.sh
FILE=recovery.json

write() { printf '%s\n' "$1" > "$FILE.new"; mv "$FILE.new" "$FILE"; }
step() { echo "== $1"; write "{\"state\": \"running\", \"step\": \"$1\", \"moment\": \"$MOMENT\", \"since\": $(date +%s)}"; }
running() { grep -q '"state": "running"' "$1" 2>/dev/null; }
said() { printf '%s' "$1" | tr -d '\\' | sed -n "s/.*\"$2\": \"\([^\"]*\).*/\1/p" | head -1; }
others() { $COMPOSE config --services | grep -vx -e db -e cache; }
ask() { local reply; reply="$(recovery "$@")" || { said "$reply" error > recovery.said; return 1; }; echo "$reply"; }

restore() {
  local away reply undo
  rm -f recovery.touched recovery.said
  step "Rebuilding your data as it was"
  ask rebuild "$MOMENT"
  step "Putting it in place"
  away=$(date +%s); touch recovery.touched
  if single; then docker stop -t 30 pawabase >/dev/null; else $COMPOSE stop -t 20 $(others) >/dev/null 2>&1; fi
  reply="$(ask end)"; undo="$(said "$reply" until)"
  if single; then
    ask swap; run_single
  else
    $COMPOSE stop -t 60 db >/dev/null 2>&1
    ask swap; database_up
    $COMPOSE exec -T -e REDISCLI_AUTH="$(env_value REDIS_PASSWORD)" cache redis-cli -p 22917 FLUSHALL >/dev/null   # what it holds is about what was just undone
    $COMPOSE up -d --no-build --wait --wait-timeout 300
  fi
  away=$(( $(date +%s) - away ))
  ask tidy; ask begin; rm -f recovery.touched
  write "{\"state\": \"done\", \"moment\": \"$MOMENT\", \"away\": $away, \"at\": $(date +%s), \"undo\": \"$undo\"}"
}

put_back() {   # nothing to do when the project was never stopped
  if [ -e recovery.touched ]; then
    if single; then docker stop -t 30 pawabase >/dev/null 2>&1 || true; else $COMPOSE stop -t 60 >/dev/null 2>&1 || true; fi
    recovery undo || true
    if single; then run_single 300 || true; else database_up || true; $COMPOSE up -d --no-build --wait --wait-timeout 300 || true; fi
    recovery begin || true; rm -f recovery.touched
  else recovery tidy || true; fi
}
fail() { write "{\"state\": \"failed\", \"moment\": \"$MOMENT\", \"at\": $(date +%s), \"error\": \"$(printf '%s' "$1" | tr -d '"\\' | tr '\n' ' ' | cut -c1-400)\"}"; }

case "${1:-}" in
  on)
    umask 077; cat > recovery.env.new
    grep -q '^RECOVERY_BUCKET=.' recovery.env.new || { rm -f recovery.env.new; echo "no RECOVERY_BUCKET was given" >&2; exit 1; }
    mv recovery.env.new recovery.env; recovery_up ;;
  off)
    recovery_on || exit 0
    docker rm -fv pawabase-recovery >/dev/null 2>&1 || true
    # without this Postgres would keep its changes for a reader that is gone
    single || $COMPOSE exec -T db psql -q -p 24583 -U postgres -d pawabase -c "SELECT pg_drop_replication_slot(slot_name) FROM pg_replication_slots WHERE slot_name = 'pawabase_recovery'" >/dev/null
    docker volume rm pawabase-recovery >/dev/null 2>&1 || true
    rm -f recovery.env "$FILE" ;;
  up) ! recovery_on || recovery_up ;;
  status)
    if recovery_on; then recovery status || echo '{"on": true, "problem": "It is not running.", "ranges": []}'; else echo '{"on": false, "ranges": []}'; fi
    cat "$FILE" 2>/dev/null || echo '{"state": "none"}' ;;
  restore)
    MOMENT="${2:?usage: recovery.sh restore <moment>}"
    [[ "$MOMENT" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]] || { echo "the moment is written like 2026-12-26T10:00:00Z" >&2; exit 2; }
    recovery_on || { echo "This project does not keep its history." >&2; exit 1; }
    ! running "$FILE" || { echo "a restore is already going on" >&2; exit 1; }
    ! running move.json || { echo "The project is being moved to Postgres. Try again when that is done." >&2; exit 1; }
    step "Getting ready"
    detached recovery "docker/vm/recovery.sh run $MOMENT" ;;
  run)   # a function called from "if" runs without errexit, so the steps run in a shell of their own that has it
    MOMENT="$2"
    if ! bash docker/vm/recovery.sh steps "$MOMENT"; then
      why="$(cat recovery.said 2>/dev/null || true)"; put_back; fail "${why:-The project did not start with that data, so it was put back as it was.}"; exit 1
    fi ;;
  steps) MOMENT="$2"; restore ;;
  mend)
    running "$FILE" || exit 0
    MOMENT="$(said "$(cat "$FILE")" moment)"
    docker start pawabase-recovery >/dev/null 2>&1 || recovery_up
    put_back; fail "The server restarted, so the project was left as it was." ;;
  *) echo "usage: recovery.sh on|off|status|restore <moment>|mend|up" >&2; exit 2 ;;
esac
