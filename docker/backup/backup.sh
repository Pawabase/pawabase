#!/bin/sh
# Every BACKUP_EVERY_HOURS: a custom-format dump of the whole database (pg_restore reads it) and a tarball of the files volume, in /backups.
# Files older than BACKUP_KEEP_DAYS are removed. A failed dump is reported and leaves no partial file behind.
set -eu
EVERY="${BACKUP_EVERY_HOURS:-24}"
KEEP="${BACKUP_KEEP_DAYS:-7}"

while true; do
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  if pg_dump -Fc -d pawabase -f "/backups/db-$stamp.dump.partial"; then
    mv "/backups/db-$stamp.dump.partial" "/backups/db-$stamp.dump"
    echo "backup: db-$stamp.dump ($(du -h "/backups/db-$stamp.dump" | cut -f1))"
  else
    rm -f "/backups/db-$stamp.dump.partial"
    echo "backup: the dump FAILED" >&2
  fi
  if [ -d /data/files ] && [ -n "$(ls -A /data/files 2>/dev/null)" ]; then
    tar -czf "/backups/files-$stamp.tar.gz" -C /data files 2>/dev/null && echo "backup: files-$stamp.tar.gz" || echo "backup: the files copy FAILED" >&2
  fi
  find /backups -type f \( -name 'db-*' -o -name 'files-*' \) -mtime "+$KEEP" -delete
  sleep "$((EVERY * 3600))"
done
