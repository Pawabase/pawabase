#!/usr/bin/env bash
# Set up a cell from this machine, in order: the data plane, then the API plane, then HTTPS. No GitHub, no passwords to type, nothing to install on the
# servers by hand. It connects with your own SSH key (the one your provider put on the servers), makes the passwords itself, and can be run again.
#
#   deploy/bin/up.sh [cell] data | api | https | all   [--tag v0.3.0] [--dry-run] [--skip-prepare]
#
#   data    prepare the data server (Docker...), start Postgres + PgBouncer + MinIO + Redis, the firewall, the certificate
#   api     prepare the API server, pull the image, start the plane (edge, gateway, worker, scheduler, agent), check it
#   https   Caddy on the API server for the hostnames in the topology
#   all     the three, in that order
# The cell may be left out when the topology has only one. The tag defaults to the newest stable tag of this repository (the image must exist).
# The API server FETCHES THE TAG from GitHub and builds it there (no image registry). If the repository is private it needs a read-only token, found in this order:
#   GIT_TOKEN                          one you provide;
#   APP_ID + APP_PRIVATE_KEY_FILE      a one-hour token made from your GitHub App (the .pem), limited to this repository, contents read;
#   gh auth token                      your own `gh` login (broader than needed: only used when nothing above is set).
# GIT_REPO=owner/name overrides the repository (default: this checkout's origin).
set -Eeuo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEPLOY=$(cd "$HERE/.." && pwd)
ROOT=$(cd "$DEPLOY/.." && pwd)
BASE_TOPOLOGY=${TOPOLOGY:-$DEPLOY/topology.yml}

CELL="" STEP="" TAG="${TAG:-}" DRY=() PREPARE=1
while [ $# -gt 0 ]; do
  case "$1" in
    data|api|https|all) STEP=$1 ;;
    --tag) TAG=$2; shift ;;
    --dry-run) DRY=(--dry-run) ;;
    --skip-prepare) PREPARE=0 ;;   # the servers already have Docker and the directories
    -h|--help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "unknown option $1" >&2; exit 2 ;;
    *) CELL=$1 ;;
  esac
  shift
done
[ -n "$STEP" ] || { echo "usage: up.sh [cell] data|api|https|all [--tag vX.Y.Z] [--dry-run]" >&2; exit 2; }

topo() { python3 "$DEPLOY/lib/topology.py" --file "${TOPOLOGY:-$BASE_TOPOLOGY}" "$@"; }
if [ -z "$CELL" ]; then
  CELL=$(python3 - "$BASE_TOPOLOGY" <<'PY'
import sys, yaml
cells = list((yaml.safe_load(open(sys.argv[1])) or {}).get("cells") or {})
print(cells[0] if len(cells) == 1 else "")
PY
)
  [ -n "$CELL" ] || { echo "name the cell: up.sh <cell> $STEP (the topology has more than one)" >&2; exit 2; }
fi
topo validate >/dev/null
export SSH_LOCAL=1

say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
get() { topo get "$CELL" "$1"; }
ssh_to() { # user host port jump -- command...
  local target=$1 port=$2 jump=$3; shift 3
  ssh -p "$port" -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 ${jump:+-J "$jump"} "$target" "$@"
}
API_TARGET="$(get api.user)@$(get api.host)"; API_PORT=$(get api.port)
DATA_TARGET="$(get data.user)@$(get data.ssh_host)"; DATA_PORT=$(get data.port)
DATA_JUMP=""; [ "$(get data.ssh_via 2>/dev/null)" != api ] || DATA_JUMP="$API_TARGET:$API_PORT"

# ── what the topology leaves for us to find out ─────────────────────────
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
python3 - "$BASE_TOPOLOGY" "$TMP/topology.yml" <<'PY'
import shutil, sys
shutil.copy(sys.argv[1], sys.argv[2])
PY
export TOPOLOGY="$TMP/topology.yml"
fill() { # key value : set data.<key> for this cell in the working copy of the topology
  python3 - "$TOPOLOGY" "$CELL" "$1" "$2" <<'PY'
import sys, yaml
path, cell, key, value = sys.argv[1:5]
doc = yaml.safe_load(open(path))
doc["cells"][cell]["data"][key] = [value] if key == "allow_from" else value
yaml.safe_dump(doc, open(path, "w"), sort_keys=False)
PY
}
# the address a server uses to reach another host: that is how the other host sees it (and the interface the other host can reach)
route_src() { # target port jump host
  ssh_to "$1" "$2" "$3" bash -s -- "$4" <<'EOS'
t=$(getent ahostsv4 "$1" | awk 'NR==1{print $1}')
[ -n "$t" ] && ip -4 route get "$t" | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1);exit}}'
EOS
}
work_out_addresses() {
  local want_allow want_bind found
  want_allow=$(python3 -c 'import sys,yaml; d=yaml.safe_load(open(sys.argv[1]))["cells"][sys.argv[2]]["data"]; a=d.get("allow_from","auto"); print("yes" if a in ("auto", None, []) else "no")' "$TOPOLOGY" "$CELL")
  want_bind=$(python3 -c 'import sys,yaml; d=yaml.safe_load(open(sys.argv[1]))["cells"][sys.argv[2]]["data"]; print("yes" if d.get("bind") in (None, "", "auto") else "no")' "$TOPOLOGY" "$CELL")
  if [ "$want_allow" = yes ]; then
    # the address the API server uses to reach the data server is the address the data server will see it come from
    found=$(route_src "$API_TARGET" "$API_PORT" "" "$(get data.host)") || true
    [ -n "$found" ] || { echo "could not work out the API server's address as the data server sees it. Set data.allow_from in the topology." >&2; exit 1; }
    echo "    the data server will accept connections from $found (the API server)"; fill allow_from "$found"
  fi
  if [ "$want_bind" = yes ]; then
    found=$(route_src "$DATA_TARGET" "$DATA_PORT" "$DATA_JUMP" "$(get api.host)") || true
    [ -n "$found" ] || { echo "could not work out which address the data services should listen on. Set data.bind in the topology." >&2; exit 1; }
    echo "    the data services will listen on $found"; fill bind "$found"
  fi
}

# ── secrets, on this machine ────────────────────────────────────────────
SECRETS_FILE="$DEPLOY/.secrets/$CELL.env"
if [ "${UP_SECRETS_FROM_ENV:-}" = 1 ]; then
  # CI: the passwords already exist as secrets of the cell's GitHub environment (made by the Bootstrap workflow) and arrive as environment variables. Only the ones
  # this step's server uses are needed.
  SECRETS_FILE="$TMP/secrets.env"; ( umask 077; : > "$SECRETS_FILE" ); missing=""
  case "$STEP" in data) want="data" ;; api) want="api" ;; https) want="" ;; *) want="api data" ;; esac
  for name in $(topo generated "$CELL" | WANT="$want" python3 -c 'import json,os,sys; w=os.environ["WANT"].split(); print(" ".join(r["name"] for r in json.load(sys.stdin) if set(w) & set(r["sides"])))'); do
    if [ -n "${!name:-}" ]; then printf '%s=%s\n' "$name" "${!name}" >> "$SECRETS_FILE"; else missing="$missing $name"; fi
  done
  [ -z "${DP_CA_B64:-}" ] || printf 'DP_CA_B64=%s\n' "$DP_CA_B64" >> "$SECRETS_FILE"
  [ -z "$missing" ] || { echo "these secrets are not set in the environment $CELL:$missing  (run the Bootstrap workflow: its first job makes them)" >&2; exit 1; }
else
  "$HERE/local-secrets.sh" "$CELL"
fi
load_secrets() { set -a; . "$SECRETS_FILE"; set +a; }

# ── the steps ────────────────────────────────────────────────────────────
step_data() {
  say "1/3 Data plane: $(get data.ssh_host)${DATA_JUMP:+ (through the API server)}"
  [ "$PREPARE" = 0 ] || SSH_JUMP="$DATA_JUMP" "$HERE/prepare-server.sh" "$DATA_TARGET" "$DATA_PORT" "$(get data.dir)"
  work_out_addresses
  load_secrets
  local log="$TMP/data.log"
  if ! "$HERE/bootstrap-data.sh" "$CELL" ${DRY[@]+"${DRY[@]}"} 2>&1 | tee "$log"; then echo "the data plane setup failed (see above)" >&2; exit 1; fi
  if [ ${#DRY[@]} -eq 0 ]; then
    local ca; ca=$(grep '^DP_CA_B64=' "$log" | tail -1 | cut -d= -f2-)
    [ -n "$ca" ] || { echo "the data server did not report its certificate" >&2; exit 1; }
    sed -i.bak '/^DP_CA_B64=/d' "$SECRETS_FILE" && rm -f "$SECRETS_FILE.bak"
    printf 'DP_CA_B64=%s\n' "$ca" >> "$SECRETS_FILE"
    echo "    data plane is up; its certificate is saved with the secrets"
    if [ -n "${GITHUB_OUTPUT:-}" ]; then
      echo "ca=$ca" >> "$GITHUB_OUTPUT"   # the workflow stores it for the API servers
      echo "data server certificate (public, not a secret) DP_CA_B64=$ca"   # also in the log: if the App cannot store it, `gh secret set DP_CA_B64` can
    fi
  fi
}

# which repository the server fetches the tag from, and the short-lived token it needs for that (none for a public repository)
git_access() {
  if [ -z "${GIT_REPO:-}" ]; then
    GIT_REPO=$(git -C "$ROOT" remote get-url origin 2>/dev/null | sed -E 's#^(git@github.com:|https://github.com/)##; s#\.git$##' || true)
    [ -n "$GIT_REPO" ] || GIT_REPO=Pawabase/pawabase
  fi
  export GIT_REPO
  if [ -n "${GIT_TOKEN:-}" ]; then echo "    the server fetches $TAG of $GIT_REPO with the token you gave"; return 0; fi
  if [ -n "${APP_ID:-}" ] && [ -n "${APP_PRIVATE_KEY_FILE:-}${APP_PRIVATE_KEY:-}" ]; then
    local key=${APP_PRIVATE_KEY:-}; [ -n "$key" ] || key=$(cat "$APP_PRIVATE_KEY_FILE")
    GIT_TOKEN=$(APP_ID="$APP_ID" APP_PRIVATE_KEY="$key" REPOSITORY="$GIT_REPO" REPOSITORIES="${GIT_REPO#*/}" PERMISSIONS="contents=read" "$ROOT/.github/actions/app-token/token.sh" generate 2>/dev/null) \
      || { echo "could not make a token from the GitHub App (APP_ID / key file)" >&2; exit 1; }
    echo "    the server fetches $TAG of $GIT_REPO with a one-hour token from your GitHub App (read-only, this repository)"; return 0
  fi
  if command -v gh >/dev/null 2>&1 && GIT_TOKEN=$(gh auth token 2>/dev/null) && [ -n "$GIT_TOKEN" ]; then
    echo "    the server fetches $TAG of $GIT_REPO with your gh login's token (set APP_ID and APP_PRIVATE_KEY_FILE to use a one-hour App token instead)"; return 0
  fi
  GIT_TOKEN=""; echo "    no token: the repository must be public"
}

step_api() {
  say "2/3 API plane: $(get api.host)"
  grep -q '^DP_CA_B64=' "$SECRETS_FILE" || [ ${#DRY[@]} -gt 0 ] || { echo "the data plane has not been set up yet: run  up.sh $CELL data  first" >&2; exit 1; }
  if [ -z "$TAG" ]; then
    TAG=$(git -C "$ROOT" tag --list 'v[0-9]*' | grep -v -- '-' | sort -V | tail -1 || true)
    [ -n "$TAG" ] || { echo "no release tag found; pass --tag vX.Y.Z" >&2; exit 2; }
  fi
  echo "    release $TAG (fetched from GitHub and built on the server)"
  [ "$PREPARE" = 0 ] || "$HERE/prepare-server.sh" "$API_TARGET" "$API_PORT" "$(get api.dir)"
  load_secrets
  # a dry run before the data plane exists has no certificate to render with: a placeholder lets it check everything else (the fetch, the build)
  if [ ${#DRY[@]} -gt 0 ] && [ -z "${DP_CA_B64:-}" ]; then export DP_CA_B64=ZHJ5LXJ1bg==; fi
  git_access
  GIT_REPO="$GIT_REPO" GIT_TOKEN="${GIT_TOKEN:-}" IMAGE_REPO=${IMAGE_REPO:-pawabase} "$HERE/deploy-cell.sh" "$CELL" "$TAG" ${DRY[@]+"${DRY[@]}"} --no-public-check
}

step_https() {
  say "3/3 HTTPS"
  [ ${#DRY[@]} -eq 0 ] || { echo "    (skipped in a dry run)"; return 0; }
  "$HERE/https.sh" "$CELL"
}

case "$STEP" in
  data) step_data ;;
  api) step_api ;;
  https) step_https ;;
  all) step_data; step_api; step_https ;;
esac

if [ ${#DRY[@]} -eq 0 ] && [ "$STEP" != data ]; then
  cat <<NEXT

Done. Check it:
  make plane-health HOST=$(get api.host) SSH_USER=$(get api.user)
  curl https://$(python3 -c 'import sys; from urllib.parse import urlsplit; print(urlsplit(sys.argv[1]).hostname)' "$(get api.url)")/health/ready
Your passwords and keys are in $SECRETS_FILE: keep a private copy.
NEXT
fi
