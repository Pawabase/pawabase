#!/usr/bin/env bash
# Tests the laptop flow (deploy/bin/up.sh): key login, secrets made locally, the addresses it works out itself, the data plane dry run.
# Docker only (two fake servers reached with an SSH key, as a person would). The Docker-installing step is not exercised here.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
DEPLOY=$(cd "$HERE/.." && pwd)
WORK=$(mktemp -d); PASS=0 FAIL=0
cleanup() { docker rm -f local-api local-data >/dev/null 2>&1; docker network rm local-net >/dev/null 2>&1; rm -rf "$WORK"; }
trap cleanup EXIT
ok() { PASS=$((PASS+1)); printf '  ok   %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  FAIL %s\n' "$1"; }
eq() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (expected '$3', got '$2')"; fi; }
has() { if grep -q -- "$3" <<<"$2"; then ok "$1"; else bad "$1 (no '$3' in: $(head -c 400 <<<"$2"))"; fi; }
lacks() { if grep -q -- "$3" <<<"$2"; then bad "$1 ('$3' leaked)"; else ok "$1"; fi; }

# a person's SSH setup: a key, in a home of its own so the real ~/.ssh is untouched
export HOME="$WORK/home"; mkdir -p "$HOME/.ssh" "$WORK/shim" && chmod 700 "$HOME/.ssh"
# ssh takes its home from the system, not from $HOME: a shim makes it read the test's own config (and keeps the real known_hosts untouched)
REAL_SSH=$(command -v ssh)
printf '#!/bin/sh\nexec "%s" -F "%s/.ssh/config" "$@"\n' "$REAL_SSH" "$HOME" > "$WORK/shim/ssh"; chmod +x "$WORK/shim/ssh"
export PATH="$WORK/shim:$PATH"
ssh-keygen -q -t ed25519 -N "" -f "$HOME/.ssh/id_ed25519" -C test
printf 'Host 127.0.0.1\n    IdentityFile %s/.ssh/id_ed25519\n    IdentitiesOnly yes\n    UserKnownHostsFile %s/.ssh/known_hosts\n' "$HOME" "$HOME" > "$HOME/.ssh/config"

docker network create local-net >/dev/null 2>&1
docker build -q -t fake-server "$HERE/fake-server" >/dev/null || { echo "cannot build the fake server"; exit 1; }
for pair in "local-api:2301" "local-data:2302"; do
  docker run -d --name "${pair%%:*}" --network local-net -p "127.0.0.1:${pair##*:}:22" -v "$HOME/.ssh/id_ed25519.pub:/authorized_keys:ro" fake-server >/dev/null
done
sleep 2

cat > "$WORK/topology.yml" <<'YAML'
cells:
  one:
    api: { host: 127.0.0.1, port: 2301, user: deploy, dir: /opt/pawabase, url: https://api.example.test, agent_url: https://agent.example.test, studio_origin: https://cloud.example.test }
    data: { host: local-data, ssh_host: 127.0.0.1, port: 2302, user: deploy, dir: /opt/pawabase-data }
YAML
export TOPOLOGY="$WORK/topology.yml"
SECRETS="$DEPLOY/.secrets/one.env"; rm -f "$SECRETS"
up() { "$DEPLOY/bin/up.sh" one "$@" 2>&1; }

echo "the data plane, from a laptop"
out=$(up data --dry-run --skip-prepare); rc=$?
eq "a dry run of the data plane succeeds with only an SSH key" "$rc" "0"; [ "$rc" = 0 ] || sed 's/^/    | /' <<<"$out"
has "the cell was found without naming a topology cell" "$out" "Data plane"
has "it worked out which address the API server connects from" "$out" "will accept connections from"
has "and which address the data services listen on" "$out" "will listen on"
has "it ran on the data server" "$out" "would run"

echo "the secrets"
[ -f "$SECRETS" ] && ok "a secrets file was made" || bad "no secrets file"
# GNU stat first: on Linux `stat -f` means "file system status" and prints that before failing
eq "it is private (mode 600)" "$(stat -c %a "$SECRETS" 2>/dev/null || stat -f %Lp "$SECRETS")" "600"
eq "11 different secrets" "$(grep -c '=' "$SECRETS")" "11"
has "the database password is in it" "$(cut -d= -f1 "$SECRETS")" "CORE_DB_PASSWORD"
lacks "no secret value reached the output" "$out" "$(grep '^PLANE_MASTER_KEY=' "$SECRETS" | cut -d= -f2)"
before=$(shasum "$SECRETS" | cut -d' ' -f1)
out=$(up data --dry-run --skip-prepare); eq "running again changes no secret" "$(shasum "$SECRETS" | cut -d' ' -f1)" "$before"
has "and says so" "$out" "0 made, 11 already there"

echo "the API plane needs the data plane first"
out=$(up api --dry-run --skip-prepare --tag v0.0.0); has "a dry run of the API plane can start before the data plane" "$out" "API plane"
out=$(up api --skip-prepare --tag v0.0.0); rc=$?; eq "a real API deploy before the data plane is refused" "$rc" "1"; has "with a plain instruction" "$out" "run  up.sh one data  first"

echo "refusals"
out=$("$DEPLOY/bin/up.sh" one 2>&1); eq "no step is a usage error" "$?" "2"
rm -f "$HOME/.ssh/id_ed25519"; ssh-keygen -q -t ed25519 -N "" -f "$HOME/.ssh/id_ed25519" -C wrong
out=$(up data --dry-run --skip-prepare); rc=$?; [ "$rc" != 0 ] && ok "a key the server does not know is refused" || bad "wrong key accepted"

rm -f "$SECRETS"; rmdir "$DEPLOY/.secrets" 2>/dev/null || true
echo; echo "passed $PASS, failed $FAIL"
[ "$FAIL" = 0 ]
