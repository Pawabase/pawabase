#!/usr/bin/env bash
# Get a CI runner ready to reach a cell's servers (GitHub Actions: run it as a step, then the later steps just work).
#
#   SSH_PRIVATE_KEY=<the private key of the API server's login>  [SSH_KNOWN_HOSTS=<ssh-keyscan -H output>]  deploy/ci/ssh-setup.sh <cell>
#
# The key comes from the repository secret PRIVATE_SSH_KEY. Without SSH_KNOWN_HOSTS the API server's host key is trusted on first use (a warning says so);
# with it, only that key is accepted. If the cell says data.ssh_via: api and data.ssh_key_on_api, the data server is reached through the API server.
set -Eeuo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TOPOLOGY=${TOPOLOGY:-$HERE/../topology.yml}
CELL=${1:?usage: ssh-setup.sh <cell>}
topo() { python3 "$HERE/../lib/topology.py" --file "$TOPOLOGY" "$@"; }
[ -n "${SSH_PRIVATE_KEY:-}" ] || { echo "::error::SSH_PRIVATE_KEY is not set (the repository secret PRIVATE_SSH_KEY holds the key for the API server login)" >&2; exit 1; }

DIR=$(mktemp -d "${RUNNER_TEMP:-${TMPDIR:-/tmp}}/pawabase-ssh.XXXXXX"); chmod 700 "$DIR"; mkdir -p "$DIR/bin"
( umask 077; printf '%s\n' "$SSH_PRIVATE_KEY" > "$DIR/key" )
ssh-keygen -y -f "$DIR/key" >/dev/null 2>&1 || { echo "::error::SSH_PRIVATE_KEY is not a valid private key (paste the whole file, BEGIN and END lines included)" >&2; exit 1; }

API_HOST=$(topo get "$CELL" api.host); API_USER=$(topo get "$CELL" api.user); API_PORT=$(topo get "$CELL" api.port)
if [ -n "${SSH_KNOWN_HOSTS:-}" ]; then printf '%s\n' "$SSH_KNOWN_HOSTS" > "$DIR/known_hosts"; STRICT=yes
else : > "$DIR/known_hosts"; STRICT=accept-new; echo "::warning::no SSH_KNOWN_HOSTS secret: the server's host key is trusted on first use. Pin it with: ssh-keyscan -H $API_HOST"; fi

REAL_SSH=$(command -v ssh)
{
  echo "REAL_SSH='$REAL_SSH'"; echo "KEY='$DIR/key'"; echo "KNOWN='$DIR/known_hosts'"; echo "STRICT='$STRICT'"
  echo "API_TARGET='$API_USER@$API_HOST'"; echo "API_PORT='$API_PORT'"
  if [ "$(topo get "$CELL" data.ssh_via 2>/dev/null)" = api ] && [ -n "$(topo get "$CELL" data.ssh_key_on_api 2>/dev/null)" ]; then
    key=$(topo get "$CELL" data.ssh_key_on_api); key=${key/#\~/\$HOME}   # ~ means the API server's home: the API server's shell expands it
    echo "NESTED_HOST='$(topo get "$CELL" data.ssh_host)'"; echo "NESTED_USER='$(topo get "$CELL" data.user)'"; echo "NESTED_PORT='$(topo get "$CELL" data.port)'"
    echo "NESTED_KEY='$key'"
  fi
} > "$DIR/env"
cp "$HERE/ssh-shim.sh" "$DIR/bin/ssh"; chmod 755 "$DIR/bin/ssh"

# the later steps of the job: the shim first in PATH, and the scripts in "connect as the person running this" mode
if [ -n "${GITHUB_PATH:-}" ]; then
  echo "$DIR/bin" >> "$GITHUB_PATH"; { echo "PAWABASE_CI_SSH_DIR=$DIR"; echo "SSH_LOCAL=1"; } >> "$GITHUB_ENV"
else
  echo "export PATH='$DIR/bin':\$PATH PAWABASE_CI_SSH_DIR='$DIR' SSH_LOCAL=1"
fi
echo "ssh ready: $API_USER@$API_HOST$( [ -n "$(grep NESTED_HOST "$DIR/env" || true)" ] && echo " and, through it, $(topo get "$CELL" data.user)@$(topo get "$CELL" data.ssh_host)")" >&2
