#!/usr/bin/env bash
# Set up, or re-apply the configuration of, one cell's DATA server. Used by the bootstrap and data-plane workflows. Never runs on a release tag.
#
#   deploy/bin/bootstrap-data.sh <cell> [--apply-config-only] [--backup-first] [--backup-only] [--dry-run]
#
# Secrets: DATA_SSH_PASSWORD and DATA_SSH_KNOWN_HOSTS (or DATA_SSH_KEY_FILE / DATA_SSH_KNOWN_HOSTS_FILE for tests), and the data-side secrets
# listed by `topology.py secrets <cell> --side data`.
set -Eeuo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEPLOY=$(cd "$HERE/.." && pwd)
TOPOLOGY=${TOPOLOGY:-$DEPLOY/topology.yml}
topo() { python3 "$DEPLOY/lib/topology.py" --file "$TOPOLOGY" "$@"; }

CELL=${1:?usage: bootstrap-data.sh <cell> [flags]}; shift
REMOTE_FLAGS=() BACKUP_FIRST=0 BACKUP_ONLY=0
for flag in "$@"; do
  case "$flag" in
    --apply-config-only|--dry-run) REMOTE_FLAGS+=("$flag") ;;
    --backup-first) BACKUP_FIRST=1 ;;
    --backup-only) BACKUP_ONLY=1; BACKUP_FIRST=1 ;;
    *) echo "unknown flag $flag" >&2; exit 4 ;;
  esac
done

topo validate >/dev/null
HOST=$(topo get "$CELL" data.ssh_host); USER_=$(topo get "$CELL" data.user); PORT=$(topo get "$CELL" data.port); REMOTE_DIR=$(topo get "$CELL" data.dir)
SCRATCH=$(mktemp -d); trap 'rm -rf "$SCRATCH"' EXIT; chmod 700 "$SCRATCH"

if ! topo secrets "$CELL" --side data >"$SCRATCH/secrets.json"; then
  MISSING=$(python3 - "$SCRATCH/secrets.json" "${DATA_SSH_KEY_FILE:+k}${DATA_SSH_KNOWN_HOSTS_FILE:+h}" <<'PY'
import json, sys
gone = json.load(open(sys.argv[1]))["missing"]
if "k" in sys.argv[2]: gone = [g for g in gone if g != "DATA_SSH_PASSWORD"]
if "h" in sys.argv[2]: gone = [g for g in gone if g != "DATA_SSH_KNOWN_HOSTS"]
print(", ".join(gone))
PY
)
  [ -z "$MISSING" ] || { echo "::error::missing secrets for the $CELL data server: $MISSING" >&2; exit 4; }
fi
KEY=${DATA_SSH_KEY_FILE:-}; KNOWN=${DATA_SSH_KNOWN_HOSTS_FILE:-}
[ -n "$KNOWN" ] || { KNOWN="$SCRATCH/known_hosts"; printf '%s\n' "${DATA_SSH_KNOWN_HOSTS:?DATA_SSH_KNOWN_HOSTS is not set (ssh-keyscan -H $HOST)}" > "$KNOWN"; }
SSH_OPTS=(-p "$PORT" -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$KNOWN" -o ConnectTimeout=20 -o ServerAliveInterval=15)
if [ -n "$KEY" ]; then
  SSH=(ssh -i "$KEY" -o BatchMode=yes -o IdentitiesOnly=yes "${SSH_OPTS[@]}")
else
  : "${DATA_SSH_PASSWORD:?DATA_SSH_PASSWORD is not set}"
  command -v sshpass >/dev/null || { echo "sshpass is not installed on this runner" >&2; exit 4; }
  export SSHPASS="$DATA_SSH_PASSWORD"
  SSH=(sshpass -e ssh -o PreferredAuthentications=password -o PubkeyAuthentication=no -o NumberOfPasswordPrompts=1 "${SSH_OPTS[@]}")
fi
REMOTE="$USER_@$HOST"

BUNDLE="$SCRATCH/bundle"; mkdir -p "$BUNDLE"
cp -r "$DEPLOY/data-plane/." "$BUNDLE/"
rm -f "$BUNDLE/bootstrap.sh.orig"
cp "$DEPLOY/data-plane/bootstrap.sh" "$DEPLOY/data-plane/backup.sh" "$BUNDLE/"
( umask 077; topo render-data-env "$CELL" > "$BUNDLE/.env" )
topo allowed-sources "$CELL" > "$BUNDLE/allowed-sources.txt"
tar -C "$BUNDLE" -czf "$SCRATCH/bundle.tgz" .

RUN_ID="$(date -u +%Y%m%dT%H%M%S)-$$-$RANDOM"
REMOTE_BUNDLE="$REMOTE_DIR/.bundle/$RUN_ID"
echo "==> $CELL data server: $REMOTE ($REMOTE_DIR)"
"${SSH[@]}" "$REMOTE" "set -e; mkdir -p '$REMOTE_DIR/.bundle' && mkdir -m 700 '$REMOTE_BUNDLE' && tar -xz -C '$REMOTE_BUNDLE'" < "$SCRATCH/bundle.tgz"

if [ "$BACKUP_FIRST" = 1 ]; then
  echo "==> backing up first"
  "${SSH[@]}" "$REMOTE" "bash '$REMOTE_BUNDLE/backup.sh' --dir '$REMOTE_DIR'" || { echo "::error::the backup failed: not changing anything"; "${SSH[@]}" "$REMOTE" "rm -rf '$REMOTE_BUNDLE'" || true; exit 4; }
fi

if [ "$BACKUP_ONLY" = 1 ]; then "${SSH[@]}" "$REMOTE" "rm -rf '$REMOTE_BUNDLE'" || true; exit 0; fi

set +e
"${SSH[@]}" "$REMOTE" "bash '$REMOTE_BUNDLE/bootstrap.sh' --dir '$REMOTE_DIR' --bundle '$REMOTE_BUNDLE' ${REMOTE_FLAGS[*]:-}"
STATUS=$?
set -e
"${SSH[@]}" "$REMOTE" "rm -rf '$REMOTE_BUNDLE'" || true
exit $STATUS
