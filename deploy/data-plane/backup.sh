#!/usr/bin/env bash
# Runs ON a cell's data server: a logical backup of every database and the S3 data, kept under <dir>/backups/<timestamp>.
#   backup.sh --dir /opt/pawabase-data [--keep 7]
# Copy the result somewhere else as well: a backup on the same disk is not a backup.
set -Eeuo pipefail
DIR=/opt/pawabase-data KEEP=7
while [ $# -gt 0 ]; do case "$1" in --dir) DIR=$2; shift 2 ;; --keep) KEEP=$2; shift 2 ;; *) echo "unknown argument $1" >&2; exit 4 ;; esac; done
compose() { docker compose -p pawabase-data --project-directory "$DIR" -f "$DIR/docker-compose.yml" --env-file "$DIR/.env" "$@"; }
OUT="$DIR/backups/$(date -u +%Y%m%dT%H%M%SZ)"; mkdir -p "$OUT"
echo "roles and settings"; compose exec -T postgres pg_dumpall -U pawabase_admin --globals-only > "$OUT/globals.sql"
for db in $(compose exec -T postgres psql -U pawabase_admin -d postgres -Atc "SELECT datname FROM pg_database WHERE NOT datistemplate AND datname <> 'postgres'"); do
  echo "database $db"; compose exec -T postgres pg_dump -U pawabase_admin -Fc "$db" > "$OUT/$db.dump"
done
echo "object storage"; compose exec -T minio sh -c 'tar -C /data -cf - .' | gzip > "$OUT/objects.tar.gz"
ls -t "$DIR/backups" | tail -n +"$((KEEP + 1))" | while read -r old; do rm -rf "$DIR/backups/$old"; done
echo "backup written to $OUT"
