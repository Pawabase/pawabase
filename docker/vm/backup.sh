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
grep -q '"state": "running"' recovery.json 2>/dev/null && say "The project is being taken back to an earlier moment. Try again when that is done."
moving && say "The project is being moved to Postgres. Try again when that is done."
# On Postgres the copy of Functions travels in the dump, in a table of its own: one file, and an older version of these scripts can restore it too.
sql() { $COMPOSE exec -T db psql -qAt -v ON_ERROR_STOP=1 -p 24583 -U postgres -d pawabase; }
with_functions() { runs functions && { single && docker exec pawabase test -d /srv/apps/functions || ! single; }; }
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
    if with_functions; then functions_copy save | docker exec -i pawabase sh -c "cat > /data/backup/functions.json.gz"; fi
    docker exec pawabase tar -C /data/backup -czf - . > "$FILE"
    docker exec pawabase rm -rf /data/backup
  else
    if with_functions; then
      functions_copy save | base64 -w0 > "$WORK/functions"
      { echo "DROP SCHEMA IF EXISTS functions_copy CASCADE; CREATE SCHEMA functions_copy; CREATE TABLE functions_copy.copy (data text);"
        echo "COPY functions_copy.copy FROM STDIN;"; cat "$WORK/functions"; printf '\n\\.\n'; } | sql
    fi
    $COMPOSE exec -T db pg_dump -p 24583 -U postgres -d pawabase -Fc > "$FILE"
    ! with_functions || echo "DROP SCHEMA IF EXISTS functions_copy CASCADE;" | sql 2>/dev/null
  fi
  curl -fsS --retry 3 -o /dev/null -T "$FILE" "$1" || say "The backup could not be stored."
  printf '{"engine": "%s", "size_bytes": %s, "sha256": "%s"}\n' "$(engine)" "$(stat -c %s "$FILE")" "$(sha256sum "$FILE" | cut -d' ' -f1)"
}

restore() {
  [ "$3" = "$(engine)" ] || say "This backup is of a project on $3 and this one is on $(engine)."
  curl -fsS --retry 3 -o "$FILE" "$1" || say "The backup could not be fetched."
  [ "$(sha256sum "$FILE" | cut -d' ' -f1)" = "$2" ] || say "The backup is damaged."
  if ! single; then   # one transaction: all of it or nothing
    # a backup made when Flowrun was a service gives rights to its login, which a newer server does not have
    echo "DO \$\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'flowrun') THEN CREATE ROLE flowrun NOLOGIN; END IF; END \$\$;" | sql
    $COMPOSE exec -T db pg_restore -p 24583 -U postgres -d pawabase --clean --if-exists --single-transaction < "$FILE"
    if with_functions && [ "$(echo "SELECT to_regclass('functions_copy.copy') IS NOT NULL" | sql)" = t ]; then
      echo "SELECT data FROM functions_copy.copy" | sql | base64 -d | functions_copy load
    fi
    echo "DROP SCHEMA IF EXISTS functions_copy CASCADE;" | sql 2>/dev/null
    return
  fi
  local image; image="$(single_image)"
  in_volume() { docker run --rm -i -v pawabase-data:/data --entrypoint sh "$image" -ec "$1"; }
  in_volume 'rm -rf /data/restore; mkdir -m 700 /data/restore; tar -C /data/restore -xzf -; [ -s /data/restore/public.db ] || [ -s /data/restore/meta.db ]' < "$FILE"
  docker stop -t 30 pawabase >/dev/null
  recovery_pause end
  in_volume 'rm -rf /data/sqlite.old; mv /data/sqlite /data/sqlite.old; mv /data/restore /data/sqlite' < /dev/null
  if run_single; then
    if with_functions && docker exec pawabase test -s /data/sqlite/functions.json.gz; then docker exec pawabase cat /data/sqlite/functions.json.gz | functions_copy load; fi
    in_volume 'rm -rf /data/sqlite.old /data/sqlite/functions.json.gz' < /dev/null; recovery_resume; return
  fi
  docker stop -t 30 pawabase >/dev/null 2>&1 || true
  in_volume 'rm -rf /data/sqlite; mv /data/sqlite.old /data/sqlite' < /dev/null; run_single || true; recovery_resume
  say "The project did not start with that backup, so it was put back as it was."
}

case "${1:-}" in
  save) save "$2" ;;
  restore) restore "$2" "$3" "$4" ;;
  *) echo "usage: backup.sh save <address> | restore <address> <sha256> <engine>" >&2; exit 2 ;;
esac
