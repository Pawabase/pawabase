#!/usr/bin/env bash
# Moves this server's project from SQLite files to Postgres. Cloud runs it over SSM:
#
#   move.sh check    what would stop the move, read while the project runs: two lines of JSON, the server's room and the rows Postgres would refuse
#   move.sh start    begins, and returns at once: it goes on by itself, also when the caller is gone
#   move.sh status   /opt/pawabase/move.json: {"state": "running" | "done" | "failed", ...}
#   move.sh forget   deletes the SQLite files a finished move kept
#
# Before the project stops: the images are pulled, and every service starts once on an empty Postgres and makes its tables. Then the project is away while
# its rows are copied and compared (tablo.database.move, in the all-in-one image), and comes back as one container per service, like any other project
# on Postgres. Until that works .env says SQLite and the old container and its volume are untouched, so whatever fails, also a server that restarts
# halfway, ends with the project as it was.
set -euo pipefail
cd /opt/pawabase
. docker/vm/lib.sh
FILE=move.json; NET=pawabase-instance_default
NEEDS_MB=1800          # what a "2 GB" server has
IMAGES_MB=5000

write() { printf '%s\n' "$1" > "$FILE.new"; mv "$FILE.new" "$FILE"; }
step() { echo "== $1"; write "{\"state\": \"running\", \"step\": \"$1\", \"since\": $(date +%s)}"; }
memory_mb() { awk '/^MemTotal/{print int($2/1024)}' /proc/meminfo; }
free_mb() { df -Pm "$(docker info -f '{{.DockerRootDir}}')" | awk 'NR==2{print $4}'; }
files_mb() { docker exec pawabase du -sm /data/sqlite | cut -f1; }
needs_mb() { echo $(( IMAGES_MB + 3 * $(files_mb) )); }
tool() { docker exec -w /srv/apps/tablo pawabase .venv/bin/python -m tablo.database.move "$@"; }
ready() {   # the reason this server cannot move, or nothing
  if ! single; then echo "This project is on Postgres already."
  elif ! docker exec pawabase test -f /srv/apps/tablo/tablo/database/move.py; then echo "Update the project first: this version cannot move."
  elif [ "$(memory_mb)" -lt "$NEEDS_MB" ]; then echo "Postgres needs a server with 2 GB of memory or more."
  elif [ "$(free_mb)" -lt "$(needs_mb)" ]; then echo "The disk is too full: the move needs $(needs_mb) MB free and there are $(free_mb)."; fi
}

waiting() {   # events the services have not all read yet
  docker exec pawabase sh -c '. /data/.env; REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli -p 22917 XINFO GROUPS pawabase:events' 2>/dev/null |
    awk 'last=="pending"||last=="lag"{n+=$1} {last=$1} END{print n+0}'
}

move() {
  local began away image services report
  began=$(date +%s); image="$(single_image)"
  . docker/vm/sizes.sh
  step "Getting ready"
  move_clear; small_swap 3500; docker_login
  docker exec pawabase cat /aio/release.json | tr -d ' \n' | sed 's/.*"parts":{\([^}]*\)}.*/\1/' | tr ',' '\n' | tr -d '"' | while IFS=: read -r part version; do
    [ "$part" = studio ] || ! runs "$part" || set_version "$part" "$version"
  done
  $COMPOSE pull --quiet
  step "Making the new database"
  services=$($COMPOSE config --services | grep -v '^gateway$')
  database_up
  $COMPOSE up -d --no-build --wait --wait-timeout 300 $services
  $COMPOSE stop -t 20 $(echo "$services" | grep -vx -e db -e cache) >/dev/null 2>&1

  step "Copying your data"
  away=$(date +%s)
  docker exec pawabase pkill -STOP traefik || true   # nothing new comes in; what did is finished
  for _ in $(seq 40); do [ "$(waiting)" = 0 ] && break; sleep 0.5; done
  docker exec pawabase pkill -KILL traefik || true
  docker stop -t 30 pawabase >/dev/null
  report="$(docker run --rm --network "$NET" -v pawabase-data:/data -w /srv/apps/tablo --entrypoint .venv/bin/python \
    -e MOVE_TO="postgres://postgres:$(env_value POSTGRES_PASSWORD)@db:24583/pawabase" -e MOVE_TABLO="postgres://tablo:$(env_value TABLO_DB_PASSWORD)@db:24583/pawabase" \
    "$image" -m tablo.database.move copy --from /data/sqlite | tee /dev/stderr | tail -1)" || { printf '%s' "$report" > move.report; exit 1; }
  if [ -z "$(env_value FILES_ROLE_ARN)$(env_value OBJECTS_ENDPOINT)" ]; then   # files kept on this disk are in the old volume
    docker run --rm -v pawabase-data:/from:ro -v pawabase-instance_files:/to --entrypoint sh "$image" -ec '[ ! -d /from/files ] || { owner=$(stat -c %u:%g /to) && cp -a /from/files/. /to/ && chown -R $owner /to; }'
  fi

  if runs functions; then   # Functions keeps its own small database, on SQLite either way
    docker run --rm -v pawabase-data:/from:ro -v pawabase-instance_functions:/to --entrypoint sh "$image" -ec '[ ! -d /from/functions ] || { owner=$(stat -c %u:%g /to) && rm -rf /to/* && cp -a /from/functions/. /to/ && chown -R $owner /to; }'
  fi

  step "Starting your project"
  docker rm pawabase >/dev/null   # it holds the ports; run_single makes it again from the volume
  $COMPOSE up -d --no-build --wait --wait-timeout 300
  sed -i 's/^PAWABASE_DB=.*/PAWABASE_DB=postgres/' .env
  cp versions.env .versions.good
  write "{\"state\": \"done\", \"seconds\": $(( $(date +%s) - began )), \"away\": $(( $(date +%s) - away )), \"at\": $(date +%s), \"report\": $report}"
}

put_back() {   # the project as it was: the files were only read
  move_clear
  docker start pawabase >/dev/null 2>&1 && curl -fs --retry 120 --retry-delay 1 --retry-all-errors -m 5 -o /dev/null http://127.0.0.1/status || run_single 300 || true
}

case "${1:-}" in
  check)
    problem="$(ready)"
    printf '{"ready": %s, "problem": "%s", "memory_mb": %s, "free_mb": %s}\n' "$([ -z "$problem" ] && echo true || echo false)" "$problem" "$(memory_mb)" "$(free_mb)"
    if [ -z "$problem" ]; then tool check --from /data/sqlite | tail -1 || true; fi ;;
  start)
    if [ "$(sed -n 's/.*"state": "running".*/yes/p' "$FILE" 2>/dev/null)" = yes ] && pgrep -f "move.sh run" >/dev/null; then echo "a move is already going on" >&2; exit 1; fi
    problem="$(ready)"; [ -z "$problem" ] || { echo "$problem" >&2; exit 1; }
    write "{\"state\": \"running\", \"step\": \"Getting ready\", \"since\": $(date +%s)}"
    # a unit of its own where there is systemd: what SSM starts can end with SSM's own command
    if [ "$(id -u)" = 0 ] && command -v systemd-run >/dev/null; then systemd-run --quiet --collect --unit "pawabase-move-$(date +%s)" /bin/bash -c 'exec bash /opt/pawabase/docker/vm/move.sh run > /opt/pawabase/move.log 2>&1'
    else setsid bash docker/vm/move.sh run > move.log 2>&1 < /dev/null & fi ;;
  run)
    rm -f move.report
    # a function called from "if" runs without errexit, so the steps run in a shell of their own that has it
    if ! bash docker/vm/move.sh steps; then
      REPORT="$(cat move.report 2>/dev/null || true)"; rm -f move.report
      last="$(sed -n 's/.*"step": "\([^"]*\)".*/\1/p' "$FILE")"
      put_back
      write "{\"state\": \"failed\", \"step\": \"$last\", \"at\": $(date +%s), \"report\": ${REPORT:-null}}"; exit 1
    fi ;;
  steps) move ;;
  status) cat "$FILE" 2>/dev/null || echo '{"state": "none"}' ;;
  forget) single && { echo "this project is on SQLite" >&2; exit 1; }; docker volume rm pawabase-data >/dev/null 2>&1 || ! docker volume inspect pawabase-data >/dev/null 2>&1 ;;
  *) echo "usage: move.sh check|start|status|forget" >&2; exit 2 ;;
esac
