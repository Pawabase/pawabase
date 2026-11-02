#!/usr/bin/env bash
# Deploy one release tag to one cell's API server. The workflow calls this; so do the tests, so what is tested is what runs.
#
#   deploy/bin/deploy-cell.sh <cell> <tag> [--dry-run] [--allow-secret-change] [--sync-env] [--no-public-check]
#   (the server's .env is never replaced unless --sync-env: see remote/deploy-plane.sh)
#
# Environment:
#   GIT_REPO             owner/name of the GitHub repository: the plane fetches the TAG of it and builds the image itself (no registry, no image pull)
#   GIT_TOKEN            a short-lived read-only token for that repository (a GitHub App installation token); only for a private repository
#   IMAGE_REPO           the local name of the image built (default pawabase), or, without GIT_REPO, where a ready-made image lives (ghcr.io/pawabase/pawabase)
#   TOPOLOGY             path of the topology file (default deploy/topology.yml)
#   the cell's secrets   see deploy/README.md; SSH_PASSWORD and SSH_KNOWN_HOSTS are the connection
#   SSH_KEY_FILE / SSH_KNOWN_HOSTS_FILE   use a key file / known_hosts file instead of the two secrets above (tests)
#   PAWABASE_DRAIN       seconds the old gateway keeps running after traffic moved (default 10)
#   COMPOSE_FILE_SRC     the docker-compose.yml to ship (default: deploy/remote/docker-compose.yml of the checked-out tag)
set -Eeuo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEPLOY=$(cd "$HERE/.." && pwd)
ROOT=$(cd "$DEPLOY/.." && pwd)
TOPOLOGY=${TOPOLOGY:-$DEPLOY/topology.yml}
topo() { python3 "$DEPLOY/lib/topology.py" --file "$TOPOLOGY" "$@"; }

CELL=${1:?usage: deploy-cell.sh <cell> <tag> [flags]}; TAG=${2:?usage: deploy-cell.sh <cell> <tag> [flags]}; shift 2
REMOTE_FLAGS=() PUBLIC_CHECK=1
[ -z "${PAWABASE_DRAIN:-}" ] || REMOTE_FLAGS+=(--drain "$PAWABASE_DRAIN")   # seconds the old gateway keeps running after traffic moved
for flag in "$@"; do
  case "$flag" in
    --dry-run|--allow-secret-change|--sync-env) REMOTE_FLAGS+=("$flag") ;;
    --no-public-check) PUBLIC_CHECK=0 ;;
    *) echo "unknown flag $flag" >&2; exit 4 ;;
  esac
done

topo validate >/dev/null
IMAGE_REPO=${IMAGE_REPO:-$(topo get "$CELL" registry 2>/dev/null || true)}
[ -n "$IMAGE_REPO" ] || { [ -z "${GIT_REPO:-}" ] || IMAGE_REPO=pawabase; }
[ -n "$IMAGE_REPO" ] || { echo "IMAGE_REPO is not set (or set GIT_REPO to build from a tag)" >&2; exit 4; }
HOST=$(topo get "$CELL" api.host); USER_=$(topo get "$CELL" api.user); PORT=$(topo get "$CELL" api.port)
REMOTE_DIR=$(topo get "$CELL" api.dir); WORKERS=$(topo get "$CELL" api.workers); PROJECT=$(topo get "$CELL" api.project)
URL=$(topo get "$CELL" api.url)

SCRATCH=$(mktemp -d); trap 'rm -rf "$SCRATCH"' EXIT
chmod 700 "$SCRATCH"

# SSH_LOCAL=1 (set by up.sh): connect as the person running this, with their own ssh keys and agent, instead of with GitHub-held passwords
[ "${SSH_LOCAL:-}" != 1 ] || export SSH_PASSWORD=${SSH_PASSWORD:-unused} SSH_KNOWN_HOSTS=${SSH_KNOWN_HOSTS:-unused}

# the secrets this side needs: name every missing one at once instead of failing on the first (the SSH pair may come from files)
if ! topo secrets "$CELL" --side api >"$SCRATCH/secrets.json"; then
  MISSING=$(python3 - "$SCRATCH/secrets.json" "${SSH_KEY_FILE:+k}${SSH_KNOWN_HOSTS_FILE:+h}" <<'PY'
import json, sys
gone = json.load(open(sys.argv[1]))["missing"]
files = sys.argv[2]
if "k" in files: gone = [g for g in gone if g != "SSH_PASSWORD"]
if "h" in files: gone = [g for g in gone if g != "SSH_KNOWN_HOSTS"]
print(", ".join(gone))
PY
)
  [ -z "$MISSING" ] || { echo "::error::missing secrets for $CELL: $MISSING" >&2; exit 4; }
fi

if [ "${SSH_LOCAL:-}" = 1 ]; then
  SSH=(ssh -p "$PORT" -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 -o ServerAliveInterval=15)
else
# ssh connection: the user's password (a GitHub environment secret) and a pinned host key, never trust-on-first-use.
# sshpass reads the password from the SSHPASS variable, so it never appears in a process list or a log.
KEY=${SSH_KEY_FILE:-}; KNOWN=${SSH_KNOWN_HOSTS_FILE:-}
if [ -z "$KNOWN" ]; then
  [ -n "${SSH_KNOWN_HOSTS:-}" ] || { echo "SSH_KNOWN_HOSTS is not set for $CELL (run: ssh-keyscan -H $HOST)" >&2; exit 4; }
  KNOWN="$SCRATCH/known_hosts"; printf '%s\n' "$SSH_KNOWN_HOSTS" > "$KNOWN"
fi
SSH_OPTS=(-p "$PORT" -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$KNOWN" -o ConnectTimeout=20 -o ServerAliveInterval=15)
if [ -n "$KEY" ]; then
  SSH=(ssh -i "$KEY" -o BatchMode=yes -o IdentitiesOnly=yes "${SSH_OPTS[@]}")
else
  [ -n "${SSH_PASSWORD:-}" ] || { echo "SSH_PASSWORD is not set for $CELL" >&2; exit 4; }
  command -v sshpass >/dev/null || { echo "sshpass is not installed on this runner" >&2; exit 4; }
  export SSHPASS="$SSH_PASSWORD"
  SSH=(sshpass -e ssh -o PreferredAuthentications=password -o PubkeyAuthentication=no -o NumberOfPasswordPrompts=1 "${SSH_OPTS[@]}")
fi
fi
REMOTE="$USER_@$HOST"

# the bundle: the blue/green compose file, the rendered .env, the server-side script and (private repository) the short-lived token for fetching the tag
BUNDLE="$SCRATCH/bundle"; mkdir -p "$BUNDLE"
cp "${COMPOSE_FILE_SRC:-$DEPLOY/remote/docker-compose.yml}" "$BUNDLE/docker-compose.yml"
cp "$DEPLOY/remote/deploy-plane.sh" "$DEPLOY/remote/Makefile" "$BUNDLE/"
( umask 077; topo render-env "$CELL" > "$BUNDLE/.env" )
chmod 600 "$BUNDLE/.env"
if [ -n "${GIT_REPO:-}" ] && [ -n "${GIT_TOKEN:-}" ]; then ( umask 077; printf '%s' "$GIT_TOKEN" > "$BUNDLE/git-token" ); fi
tar -C "$BUNDLE" -czf "$SCRATCH/bundle.tgz" .

RUN_ID="$(date -u +%Y%m%dT%H%M%S)-$$-$RANDOM"
REMOTE_BUNDLE="$REMOTE_DIR/.deploy/incoming/$RUN_ID"
echo "==> $CELL: $TAG -> $REMOTE ($REMOTE_DIR)"
"${SSH[@]}" "$REMOTE" "set -e; mkdir -p '$REMOTE_DIR/.deploy/incoming' && mkdir -m 700 '$REMOTE_BUNDLE' && tar -xz -C '$REMOTE_BUNDLE'" < "$SCRATCH/bundle.tgz"

# the registry credentials (if the image is private) travel on stdin-less env, never in the process list
REMOTE_ENV=""
[ -n "${REGISTRY_TOKEN:-}" ] && REMOTE_ENV="REGISTRY_USER='${REGISTRY_USER:-token}' REGISTRY_TOKEN='${REGISTRY_TOKEN}' "

set +e
"${SSH[@]}" "$REMOTE" "${REMOTE_ENV}bash '$REMOTE_BUNDLE/deploy-plane.sh' --dir '$REMOTE_DIR' --bundle '$REMOTE_BUNDLE' --project '$PROJECT' --image '$IMAGE_REPO' ${GIT_REPO:+--repo '$GIT_REPO'} ${GIT_URL:+--git-url '$GIT_URL'} --tag '$TAG' --workers '$WORKERS' ${GIT_REPO:+${PAWABASE_NO_PRUNE:---prune-cache}} ${REMOTE_FLAGS[*]:-}"
STATUS=$?
set -e
"${SSH[@]}" "$REMOTE" "rm -rf '$REMOTE_BUNDLE'" || true
if [ $STATUS -ne 0 ]; then
  case $STATUS in
    1) echo "::error::$CELL: $TAG failed and the previous version was restored" ;;
    2) echo "::error::$CELL: $TAG failed AND the restore failed: the plane needs attention now" ;;
    3) echo "::error::$CELL: $TAG failed and was left for a person (destructive migration, or no previous version)" ;;
    4) echo "::error::$CELL: $TAG was refused before anything changed" ;;
  esac
  exit $STATUS
fi

# a last look from outside: does the public address answer (through Caddy and any CDN)? A bare IP is served with Caddy's own certificate, which curl cannot verify.
INSECURE=""; case "$URL" in https://[0-9]*) INSECURE="-k" ;; esac
if [ "$PUBLIC_CHECK" = 1 ] && [[ ! " ${REMOTE_FLAGS[*]:-} " =~ " --dry-run " ]]; then
  for _ in 1 2 3 4 5 6; do
    if curl -fsS $INSECURE --max-time 10 -o /dev/null "$URL/health/ready"; then echo "==> public check ok: $URL/health"; exit 0; fi
    sleep 5
  done
  echo "::warning::$CELL: deployed, but $URL/health did not answer from the runner (check Caddy / DNS / the CDN)"
fi
