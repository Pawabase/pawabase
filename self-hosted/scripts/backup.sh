#!/bin/bash
# backup.sh now | loop | check. Runs inside the backups container.
set -euo pipefail
umask 077

fingerprint() { printf '%s' "$PAWABASE_SECRET" | sha256sum | cut -c1-16; }

newest_age() {  # seconds since the newest complete backup; a very large number when there is none
  local newest
  newest=$(ls -1d /backups/2* 2>/dev/null | tail -1 || true)
  [ -n "$newest" ] && echo $(($(date +%s) - $(stat -c %Y "$newest"))) || echo 999999999
}

take() {
  local name part
  name=$(date -u +%Y%m%d-%H%M%S)
  part="/backups/.part-$name"
  rm -rf /backups/.part-*
  mkdir -p "$part"
  pg_dump --format=custom --file="$part/database.dump"
  # Files may be written while they are read; tar says so with status 1, which is fine.
  tar -C /data --numeric-owner --exclude=./runner -czf "$part/files.tar.gz" . || [ $? -eq 1 ]
  printf 'version=%s\nsecret=%s\n' "$PAWABASE_VERSION" "$(fingerprint)" > "$part/about"
  (cd "$part" && sha256sum database.dump files.tar.gz about > checksums)
  chown -R "$BACKUP_OWNER" "$part" /backups
  mv "$part" "/backups/$name"
  find /backups -mindepth 1 -maxdepth 1 -type d -name '2*' -mmin +$((BACKUP_KEEP_DAYS * 1440)) ! -name "$name" -exec rm -rf {} +
  echo "backup $name: $(du -sh "/backups/$name" | cut -f1)"
}

case "${1:-now}" in
  now) take ;;
  check) [ "$(newest_age)" -lt $((BACKUP_EVERY_HOURS * 7200)) ] ;;
  loop)
    trap 'exit 0' TERM INT
    while true; do
      if [ "$(newest_age)" -ge $((BACKUP_EVERY_HOURS * 3600)) ]; then
        # In its own shell, so that a failure stops that backup and not the schedule.
        "$0" now || echo "backup failed; trying again in 10 minutes" >&2
      fi
      sleep 600 & wait $!
    done ;;
  *) echo "usage: backup.sh now|loop|check" >&2; exit 2 ;;
esac
