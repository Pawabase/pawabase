#!/usr/bin/env bash
# Make the passwords and keys a cell needs, once, into deploy/.secrets/<cell>.env on THIS machine (mode 600, git-ignored). Used by up.sh.
# A value that is already there is never replaced (changing the master key or the agent seed would lock projects out of their data).
# Prints names only, never values.   deploy/bin/local-secrets.sh <cell>
set -Eeuo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TOPOLOGY=${TOPOLOGY:-$HERE/../topology.yml}
CELL=${1:?usage: local-secrets.sh <cell>}
FILE=${SECRETS_FILE:-$HERE/../.secrets/$CELL.env}
command -v openssl >/dev/null || { echo "openssl is required" >&2; exit 4; }
( umask 077; mkdir -p "$(dirname "$FILE")"; touch "$FILE" ); chmod 600 "$FILE"

made=0 kept=0
while IFS=$'\t' read -r name size; do
  if grep -q "^$name=" "$FILE"; then kept=$((kept+1)); continue; fi
  printf '%s=%s\n' "$name" "$(openssl rand -hex "$size")" >> "$FILE"
  made=$((made+1))
done < <(python3 "$HERE/../lib/topology.py" --file "$TOPOLOGY" generated "$CELL" | python3 -c '
import json, sys
seen = set()
for row in json.load(sys.stdin):          # a secret shared by the two servers appears once: both servers read the same value from this file
    if row["name"] not in seen:
        seen.add(row["name"]); print(row["name"] + "\t" + str(row["bytes"]))')
echo "secrets for $CELL: $made made, $kept already there ($FILE)"
if [ "$made" -gt 0 ]; then
  echo "BACK THIS FILE UP somewhere safe and private (a password manager): it holds the master key and agent seed, and nothing else can recover them."
fi
