#!/usr/bin/env bash
# Make the secrets a cell needs, and store them as GitHub environment secrets. Nobody types or sees them: the database, Redis and MinIO passwords,
# the plane's internal/JWT/master keys, the agent seed and the Studio secret are random values created here.
#
#   deploy/bin/generate-secrets.sh <cell> [--dry-run]
#
# Safe to run again: a secret that already exists is never touched (changing the master key or the agent seed would lock projects out of their data),
# and a value shared by two servers is created once and written to both environments, so the two always agree. The environments `<cell>` and
# `<cell>-data` must exist (Settings -> Environments). Needs `gh`, `openssl`, python3 and GH_TOKEN with permission to write secrets (the GitHub App's
# token: permissions secrets=write). The values are piped straight into `gh secret set` and are never printed.
#
# What it cannot make: the servers' SSH passwords and host keys (SSH_PASSWORD, SSH_KNOWN_HOSTS and the DATA_ pair) and optional mail settings.
set -Eeuo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TOPOLOGY=${TOPOLOGY:-$HERE/../topology.yml}
CELL=${1:?usage: generate-secrets.sh <cell> [--dry-run]}; shift
DRY=0; [ "${1:-}" = "--dry-run" ] && DRY=1
REPO=${GH_REPO:-${GITHUB_REPOSITORY:-}}
[ -n "$REPO" ] || { echo "::error::generate-secrets: set GH_REPO or GITHUB_REPOSITORY (owner/name)" >&2; exit 4; }
command -v gh >/dev/null || { echo "::error::generate-secrets: gh is required" >&2; exit 4; }
command -v openssl >/dev/null || { echo "::error::generate-secrets: openssl is required" >&2; exit 4; }

PLAN=$(python3 "$HERE/../lib/topology.py" --file "$TOPOLOGY" generated "$CELL")
SCRATCH=$(mktemp -d); trap 'rm -rf "$SCRATCH"' EXIT

# which secrets each environment already has (names only: GitHub never returns a value)
python3 -c 'import json,sys; print("\n".join(sorted({e for r in json.load(sys.stdin) for e in r["environments"]})))' <<<"$PLAN" > "$SCRATCH/envs"
while read -r env; do
  if ! gh secret list --env "$env" --repo "$REPO" --json name --jq '.[].name' > "$SCRATCH/have.$env" 2> "$SCRATCH/err"; then
    echo "::error::generate-secrets: cannot read the secrets of environment '$env' in $REPO: $(head -c 200 "$SCRATCH/err"). Create the environment (Settings -> Environments) and give the token 'secrets: write'." >&2
    exit 4
  fi
done < "$SCRATCH/envs"
has() { grep -qx -- "$2" "$SCRATCH/have.$1"; }

created=() kept=() conflicts=()
while IFS=$'\t' read -r name size environments; do
  present=() missing=()
  for env in $environments; do if has "$env" "$name"; then present+=("$env"); else missing+=("$env"); fi; done
  if [ ${#missing[@]} -eq 0 ]; then kept+=("$name"); continue; fi
  if [ ${#present[@]} -gt 0 ]; then
    # one server has it and the other does not: GitHub will not tell us the value, so it cannot be copied across
    conflicts+=("$name (set in ${present[*]}, missing in ${missing[*]})"); continue
  fi
  if [ "$DRY" = 1 ]; then created+=("$name -> $environments"); continue; fi
  value=$(openssl rand -hex "$size")
  for env in $environments; do
    printf '%s' "$value" | gh secret set "$name" --env "$env" --repo "$REPO" >/dev/null \
      || { echo "::error::generate-secrets: could not store $name in $env" >&2; exit 1; }
  done
  unset value
  created+=("$name -> $environments")
done < <(python3 -c 'import json,sys; [print("\t".join([r["name"], str(r["bytes"]), " ".join(r["environments"])])) for r in json.load(sys.stdin)]' <<<"$PLAN")

verb=$([ "$DRY" = 1 ] && echo "would create" || echo "created")
{
  echo "### Secrets for \`$CELL\`"
  echo "- $verb: ${#created[@]}${created[*]:+ ($(printf '%s; ' "${created[@]}" | sed 's/; $//'))}"
  echo "- already there, left alone: ${#kept[@]}${kept[*]:+ ($(printf '%s, ' "${kept[@]}" | sed 's/, $//'))}"
  [ ${#conflicts[@]} -eq 0 ] || echo "- **needs a person:** $(printf '%s; ' "${conflicts[@]}" | sed 's/; $//')"
} | tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}"
if [ "$DRY" != 1 ] && [ ${#created[@]} -gt 0 ]; then
  echo "GitHub does not show a secret's value again. The servers keep the ones they use (the .env on the API server): back up the master key and the agent seed from there."
fi
if [ ${#conflicts[@]} -gt 0 ]; then
  echo "::error::generate-secrets: ${#conflicts[@]} secret(s) exist in only one environment; set the missing one by hand with the same value, or delete the existing one and run this again" >&2
  exit 1
fi
