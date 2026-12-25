#!/usr/bin/env bash
# A backup of this server's project, made here and sent to an address Cloud signed, so no other machine needs to reach the database.
#
#   backup.sh save <address>                       PUTs one file there and prints {"engine", "size_bytes", "sha256"}
#   backup.sh restore <address> <sha256> <engine>  GETs it back. On SQLite the project is away for the seconds it takes to start
#
# The project keeps running while a backup is made: Postgres and SQLite both give a copy of one moment. Uploaded files are in the project's file
# store and are not part of it.
set -euo pipefail
cd /opt/pawabase
. docker/vm/lib.sh
WORK="$(mktemp -d /opt/pawabase/backup.XXXXXX)"; trap 'rm -rf "$WORK"' EXIT
FILE="$WORK/file"
engine() { if single; then echo sqlite; else echo postgres; fi; }
moving() { grep -q '"state": "running"' move.json 2>/dev/null; }
say() { echo "$*" >&2; exit 1; }
moving && say "The project is being moved to Postgres. Try again when that is done."
python() { docker exec -i pawabase /srv/apps/tablo/.venv/bin/python -; }

save() {
  if single; then
    docker exec pawabase rm -rf /data/backup
    python <<'PY'
import os, pathlib, sqlite3
to = pathlib.Path("/data/backup"); to.mkdir(mode=0o700)
for path in sorted(pathlib.Path("/data/sqlite").glob("*.db")):
    here, there = sqlite3.connect(f"file:{path}?mode=ro", uri=True), sqlite3.connect(to / path.name)
    here.backup(there); there.close(); here.close()
PY
    docker exec pawabase tar -C /data/backup -czf - . > "$FILE"
    docker exec pawabase rm -rf /data/backup
  else $COMPOSE exec -T db pg_dump -p 24583 -U postgres -d pawabase -Fc > "$FILE"; fi
  curl -fsS --retry 3 -o /dev/null -T "$FILE" "$1" || say "The backup could not be stored."
  printf '{"engine": "%s", "size_bytes": %s, "sha256": "%s"}\n' "$(engine)" "$(stat -c %s "$FILE")" "$(sha256sum "$FILE" | cut -d' ' -f1)"
}

restore() {
  [ "$3" = "$(engine)" ] || say "This backup is of a project on $3 and this one is on $(engine)."
  curl -fsS --retry 3 -o "$FILE" "$1" || say "The backup could not be fetched."
  [ "$(sha256sum "$FILE" | cut -d' ' -f1)" = "$2" ] || say "The backup is damaged."
  if ! single; then   # one transaction: all of it or nothing
    $COMPOSE exec -T db pg_restore -p 24583 -U postgres -d pawabase --clean --if-exists --single-transaction < "$FILE"; return
  fi
  local image; image="$(single_image)"
  in_volume() { docker run --rm -i -v pawabase-data:/data --entrypoint sh "$image" -ec "$1"; }
  in_volume 'rm -rf /data/restore; mkdir -m 700 /data/restore; tar -C /data/restore -xzf -; [ -s /data/restore/public.db ] || [ -s /data/restore/meta.db ]' < "$FILE"
  docker stop -t 30 pawabase >/dev/null
  in_volume 'rm -rf /data/sqlite.old; mv /data/sqlite /data/sqlite.old; mv /data/restore /data/sqlite' < /dev/null
  if run_single; then in_volume 'rm -rf /data/sqlite.old' < /dev/null; return; fi
  docker stop -t 30 pawabase >/dev/null 2>&1 || true
  in_volume 'rm -rf /data/sqlite; mv /data/sqlite.old /data/sqlite' < /dev/null; run_single || true
  say "The project did not start with that backup, so it was put back as it was."
}

case "${1:-}" in
  save) save "$2" ;;
  restore) restore "$2" "$3" "$4" ;;
  *) echo "usage: backup.sh save <address> | restore <address> <sha256> <engine>" >&2; exit 2 ;;
esac
