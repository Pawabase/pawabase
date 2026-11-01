#!/usr/bin/env bash
# Tests reaching a data server that has no public address: GitHub's runner SSHes to the API server and from there to the data server (data.ssh_via: api).
#
# Docker only. Two networks: `jump-pub` holds the client (the "runner") and the API server; `jump-priv` holds the API server and the data server.
# The data server is on `jump-priv` alone, so the client cannot reach it directly: only the hop through the API server works.
#   deploy/tests/jump.sh
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
PW_API="api-pw-$RANDOM$RANDOM" PW_DATA="data-pw-$RANDOM$RANDOM"
rc=0
cleanup() { docker rm -f jump-api jump-data >/dev/null 2>&1; docker network rm jump-pub jump-priv >/dev/null 2>&1; }
trap cleanup EXIT
cleanup
docker network create jump-pub >/dev/null && docker network create jump-priv >/dev/null || { echo "cannot create networks"; exit 1; }
docker build -q -t fake-server "$HERE/fake-server" >/dev/null || { echo "cannot build the fake server"; exit 1; }
docker run -d --name jump-api  --network jump-pub  -e DEPLOY_PASSWORD="$PW_API"  fake-server >/dev/null
docker network connect jump-priv jump-api
docker run -d --name jump-data --network jump-priv -e DEPLOY_PASSWORD="$PW_DATA" fake-server >/dev/null
sleep 2
# the servers' host keys, the way `ssh-keyscan` would write them (read from the containers: the data server cannot be scanned from outside)
HOSTKEY_API="jump-api $(docker exec jump-api cat /etc/ssh/ssh_host_ed25519_key.pub | cut -d' ' -f1,2)"
HOSTKEY_DATA="jump-data $(docker exec jump-data cat /etc/ssh/ssh_host_ed25519_key.pub | cut -d' ' -f1,2)"

docker run --rm --network jump-pub -v "$REPO:/repo:ro" -e PW_API="$PW_API" -e PW_DATA="$PW_DATA" -e HOSTKEY_API="$HOSTKEY_API" -e HOSTKEY_DATA="$HOSTKEY_DATA" alpine:3.20 sh -c '
  apk add --no-cache bash openssh-client sshpass python3 py3-yaml >/dev/null 2>&1 || { echo "cannot install the client tools"; exit 1; }
  exec bash /repo/deploy/tests/jump-client.sh'
rc=$?
exit $rc
