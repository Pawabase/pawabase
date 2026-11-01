#!/usr/bin/env bash
# Tests how the GitHub runner reaches a cell: it logs in to the API server with a private key (the secret PRIVATE_SSH_KEY) and reaches the data server, which has
# no public address, THROUGH the API server using the key that is stored on the API server (data.ssh_key_on_api). Runs the real deploy/ci/ssh-setup.sh and then the
# real deploy/bin/up.sh as the Bootstrap workflow does. Docker only.   deploy/tests/ci-ssh.sh
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
WORK=$(cd "$(mktemp -d)" && pwd -P)
reset() { docker rm -f ci-api ci-data >/dev/null 2>&1; docker network rm ci-pub ci-priv >/dev/null 2>&1; }
trap 'reset; rm -rf "$WORK"' EXIT
reset
ssh-keygen -q -t ed25519 -N "" -f "$WORK/runner" -C runner      # PRIVATE_SSH_KEY: the runner's key, authorised on the API server
ssh-keygen -q -t ed25519 -N "" -f "$WORK/keypair" -C keypair    # keypair.pem: lives on the API server, authorised on the data server
ssh-keygen -q -t ed25519 -N "" -f "$WORK/other" -C stranger     # a key nobody authorised
docker network create ci-pub >/dev/null && docker network create ci-priv >/dev/null || { echo "cannot create networks"; exit 1; }
docker build -q -t fake-server "$HERE/fake-server" >/dev/null || { echo "cannot build the fake server"; exit 1; }
docker run -d --name ci-api  --network ci-pub  -v "$WORK/runner.pub:/authorized_keys:ro" fake-server >/dev/null
docker network connect ci-priv ci-api
docker run -d --name ci-data --network ci-priv -v "$WORK/keypair.pub:/authorized_keys:ro" fake-server >/dev/null
sleep 2
docker cp "$WORK/keypair" ci-api:/home/deploy/keypair.pem && docker exec -u root ci-api sh -c 'chown deploy: /home/deploy/keypair.pem && chmod 600 /home/deploy/keypair.pem'

docker run --rm --network ci-pub -v "$REPO:/repo:ro" -v "$WORK:/keys:ro" alpine:3.20 sh -c '
  apk add --no-cache bash openssh-client python3 py3-yaml coreutils >/dev/null 2>&1 || { echo "cannot install the client tools"; exit 1; }
  exec bash /repo/deploy/tests/ci-ssh-client.sh'
