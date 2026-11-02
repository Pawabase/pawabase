#!/usr/bin/env bash
# End-to-end test of the (blue/green) deploy path with Docker, no cloud needed:
#   a local registry, two fake API servers (sshd + the host's Docker; their app directory is mounted at the same path as on the host, because the
#   edge's configuration is bind-mounted by the host's Docker), a fake Pawabase image, and the real scripts
#   (deploy/bin/deploy-cell.sh -> ssh -> deploy/remote/deploy-plane.sh) driven exactly as the release workflow drives them.
#
#   deploy/tests/run.sh            run everything, clean up afterwards
#   KEEP=1 deploy/tests/run.sh     leave the containers running to look around
set -uo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
DEPLOY=$(cd "$HERE/.." && pwd)
WORK=$(cd "$(mktemp -d)" && pwd -P)
REG_PORT=${REG_PORT:-5055}
REPO="localhost:$REG_PORT/pawabase"
PASS=0 FAIL=0
FAILED=()

say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
ok() { PASS=$((PASS+1)); printf '  \033[32mok\033[0m   %s\n' "$*"; }
bad() { FAIL=$((FAIL+1)); FAILED+=("$*"); printf '  \033[31mFAIL\033[0m %s\n' "$*"; }
expect_eq() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (expected '$3', got '$2')"; fi; }
expect_contains() { if grep -q -- "$3" <<<"$2"; then ok "$1"; else bad "$1 (no '$3' in output)"; fi; }
expect_absent() { if grep -q -- "$3" <<<"$2"; then bad "$1 ('$3' leaked into output)"; else ok "$1"; fi; }

cleanup() {
  local rc=$?
  [ "${KEEP:-0}" = 1 ] && { echo "KEEP=1: leaving containers up (work dir $WORK)"; exit $rc; }
  for cell in eu-1 ng-1; do
    docker compose -p "pawabase-$cell" down -v --remove-orphans >/dev/null 2>&1 || true
  done
  docker rm -f fake-server-eu-1 fake-server-ng-1 deploy-test-registry >/dev/null 2>&1 || true
  docker network rm deploy-test >/dev/null 2>&1 || true
  rm -rf "$WORK"
  exit $rc
}
trap cleanup EXIT

# ── setup ───────────────────────────────────────────────────────────────────
say "setup"
TEST_PASSWORD="pw-$RANDOM-$RANDOM"
command -v sshpass >/dev/null || { echo "sshpass is required (apt-get install sshpass / brew install sshpass)"; exit 1; }
docker network create deploy-test >/dev/null 2>&1 || true
docker rm -f deploy-test-registry >/dev/null 2>&1 || true
docker run -d --name deploy-test-registry --network deploy-test -p "127.0.0.1:$REG_PORT:5000" registry:2 >/dev/null || { echo "cannot start the registry"; exit 1; }

docker build -q -t fake-server "$HERE/fake-server" >/dev/null
sshport() { case $1 in eu-1) echo 2201 ;; ng-1) echo 2202 ;; esac; }
for cell in eu-1 ng-1; do
  docker rm -f "fake-server-$cell" >/dev/null 2>&1 || true
  mkdir -p "$WORK/app-$cell" && chmod 777 "$WORK/app-$cell"
  docker run -d --name "fake-server-$cell" --network deploy-test -p "127.0.0.1:$(sshport "$cell"):22" -v "$WORK/app-$cell:$WORK/app-$cell" \
    -v /var/run/docker.sock:/var/run/docker.sock -e DEPLOY_PASSWORD="$TEST_PASSWORD" fake-server >/dev/null
done
sleep 2
: > "$WORK/known_hosts"
for cell in eu-1 ng-1; do ssh-keyscan -p "$(sshport "$cell")" -H 127.0.0.1 2>/dev/null >> "$WORK/known_hosts"; done
[ -s "$WORK/known_hosts" ] && ok "fake servers answer on SSH" || { bad "fake servers did not start"; exit 1; }

# images: v1.0.0 and v1.1.0 healthy; v1.2.0 starts but is unhealthy; v1.3.0 healthy; v1.4.0 unhealthy AND marked destructive
build() { # tag health destructive
  docker build -q -t "$REPO:$1" --build-arg FAKE_HEALTH="$2" --build-arg FAKE_VERSION="$1" --build-arg DESTRUCTIVE="${3:-false}" "$HERE/fake-pawabase" >/dev/null &&
  docker push -q "$REPO:$1" >/dev/null
}
build v1.0.0 ok && build v1.1.0 ok && build v1.2.0 bad && build v1.3.0 ok && build v1.4.0 bad true && ok "images built and pushed to the local registry" || { bad "image build failed"; exit 1; }
for t in v1.0.0 v1.1.0 v1.2.0 v1.3.0 v1.4.0; do docker rmi "$REPO:$t" >/dev/null 2>&1; done   # force a real pull on the "server"

# topology and secrets
cat > "$WORK/topology.yml" <<YAML
registry: $REPO
cells:
  eu-1:
    name: Frankfurt
    api:
      host: 127.0.0.1
      port: 2201
      dir: $WORK/app-eu-1
      url: https://api-1.example.test
      agent_url: https://agent-1.example.test
      studio_origin: https://cloud.example.test
      workers: 2
      canary: true
      gateway_port: 18080
      agent_port: 18090
      project: pawabase-eu-1
    data: { host: 10.9.0.5, ssh_host: 127.0.0.1, port: 2201, allow_from: [10.9.0.4], sslmode: require }
  ng-1:
    name: Lagos
    api:
      host: 127.0.0.1
      port: 2202
      dir: $WORK/app-ng-1
      url: https://api-2.example.test
      agent_url: https://agent-2.example.test
      studio_origin: https://cloud.example.test
      workers: 1
      gateway_port: 28080
      agent_port: 28090
      project: pawabase-ng-1
    data: { host: 10.9.1.5, ssh_host: 127.0.0.1, port: 2202, allow_from: [10.9.1.4], sslmode: require }
YAML
# a copy where eu-1's data plane "cannot be reached" (the fake image fails its check when told to)
sed 's|      project: pawabase-eu-1|      project: pawabase-eu-1\n      env: { FAKE_CHECK: fail }|' "$WORK/topology.yml" > "$WORK/topology-broken-data.yml"

export IMAGE_REPO="$REPO" TOPOLOGY="$WORK/topology.yml" SSH_PASSWORD="$TEST_PASSWORD" SSH_KNOWN_HOSTS_FILE="$WORK/known_hosts"
export PLANE_INTERNAL_SECRET=INTERNAL-sekret-111 PLANE_JWT_SECRET=JWT-sekret-222 PLANE_MASTER_KEY=MASTER-sekret-333 STUDIO_SECRET=STUDIO-sekret-444
export AGENT_SEED=SEED-sekret-555 AGENT_ADMIN_PASSWORD=ADMINPW-sekret-666 CORE_DB_PASSWORD=COREPW-sekret-777 DP_REDIS_PASSWORD=REDISPW-sekret-888 DP_MINIO_ROOT_PASSWORD=MINIOPW-sekret-999
export DP_PG_ADMIN_PASSWORD=PGADMIN-sekret-101 DP_PGBOUNCER_PASSWORD=PGB-sekret-202 DATA_SSH_PASSWORD="$TEST_PASSWORD" DATA_SSH_KNOWN_HOSTS_FILE="$WORK/known_hosts"
SECRETS_RE='sekret-'
export PAWABASE_DRAIN=2

deploy() { "$DEPLOY/bin/deploy-cell.sh" "$@" --no-public-check 2>&1; }
remote() { local cell=$1; shift; SSHPASS="$TEST_PASSWORD" sshpass -e ssh -p "$(sshport "$cell")" -o UserKnownHostsFile="$WORK/known_hosts" -o PubkeyAuthentication=no deploy@127.0.0.1 "$@"; }
appdir() { echo "$WORK/app-$1"; }
current() { remote "$1" "cat '$(appdir "$1")/.deploy/current' 2>/dev/null" || true; }
live_slot() { remote "$1" "cat '$(appdir "$1")/.deploy/slot' 2>/dev/null" || true; }
gw() { echo "pawabase-$1-gateway-$2-1"; }
running_tag() { docker inspect --format '{{.Config.Image}}' "$(gw "$1" "$(live_slot "$1")")" 2>/dev/null | sed 's/.*://'; }
health() { docker inspect --format '{{.State.Health.Status}}' "$(gw "$1" "$(live_slot "$1")")" 2>/dev/null; }
port_of() { case $1 in eu-1) echo 18080 ;; ng-1) echo 28080 ;; esac; }
served_slot() { curl -s -D - -o /dev/null --max-time 3 "http://127.0.0.1:$(port_of "$1")/health" | tr -d '\r' | awk 'tolower($1)=="x-pawabase-slot:" {print $2}'; }
running() { docker ps --filter "name=^$1$" -q | wc -l | tr -d ' '; }

# ── A. the topology tooling ────────────────────────────────────────────────
say "A. topology and matrix"
t() { python3 "$DEPLOY/lib/topology.py" --file "$WORK/topology.yml" "$@"; }
expect_contains "validates" "$(t validate 2>&1)" "2 cell"
m=$(t matrix --tag v1.2.3); expect_contains "canary cell first" "$m" '"canary": {"include": \[{"cell": "eu-1"'; expect_contains "the other cell follows" "$m" '"rest": {"include": \[{"cell": "ng-1"'
m=$(t matrix --tag v1.2.3-rc.1); expect_contains "an rc tag skips cells that are not staging" "$m" '"cells": \[\]'
t matrix --tag main >/dev/null 2>&1; expect_eq "a non-release tag is refused" "$?" "2"
t matrix --tag v1.0.0 --cells nope >/dev/null 2>&1; expect_eq "an unknown cell is refused" "$?" "2"
printf 'cells:\n  a:\n    api: {host: h, url: https://x, agent_url: https://y, studio_origin: https://z, gateway_port: 1}\n    data: {host: d, allow_from: [x]}\n  b:\n    api: {host: h, url: https://x, agent_url: https://y, studio_origin: https://z, gateway_port: 1}\n    data: {host: d2, allow_from: [x]}\n' > "$WORK/dup.yml"
python3 "$DEPLOY/lib/topology.py" --file "$WORK/dup.yml" validate >/dev/null 2>&1; expect_eq "two cells on one port of one host are refused" "$?" "2"
env=$(t render-env eu-1)
expect_contains "env: namespace is the cell" "$env" "PAWABASE_NAMESPACE=eu-1"
expect_contains "env: the core database goes through PgBouncer on the cell's own data server" "$env" "@10.9.0.5:6432/pawabase_core"
expect_contains "env: the agent's database map points at the same data server" "$env" '"data":"postgres://{role}:{password}@10.9.0.5:6432/'
expect_contains "env: the other cell points at ITS data server" "$(t render-env ng-1)" "@10.9.1.5:6432/pawabase_core"
(unset AGENT_SEED; t render-env eu-1 >/dev/null 2>&1); expect_eq "a missing secret stops the render" "$?" "2"

# ── B. first deploy, upgrade ───────────────────────────────────────────────
say "B. first deploy and upgrade (eu-1)"
out=$(deploy eu-1 v1.0.0); rc=$?; expect_eq "first deploy exits 0" "$rc" "0"; [ "$rc" = 0 ] || sed 's/^/    | /' <<<"$out"
expect_eq "current is v1.0.0" "$(current eu-1)" "v1.0.0"
expect_eq "the container runs v1.0.0" "$(running_tag eu-1)" "v1.0.0"
expect_eq "and is healthy" "$(health eu-1)" "healthy"
expect_eq "the first release lives in the blue slot" "$(live_slot eu-1)" "blue"
expect_eq "and is what the edge serves" "$(served_slot eu-1)" "blue"
expect_eq "two workers run" "$(docker ps --filter label=com.docker.compose.project=pawabase-eu-1 --filter label=com.docker.compose.service=worker -q | wc -l | tr -d ' ')" "2"
expect_absent "no secret value reaches the log" "$out" "$SECRETS_RE"
out=$(deploy eu-1 v1.1.0); expect_eq "upgrade exits 0" "$?" "0"
expect_eq "current is v1.1.0" "$(current eu-1)" "v1.1.0"
expect_eq "the container runs v1.1.0" "$(running_tag eu-1)" "v1.1.0"
expect_eq "the new release took the other slot" "$(live_slot eu-1)/$(served_slot eu-1)" "green/green"
expect_eq "the old slot was stopped" "$(running "$(gw eu-1 blue)")" "0"
expect_eq "the edge is a single container that was not restarted" "$(running pawabase-eu-1-edge-1)" "1"
out=$(deploy eu-1 v1.1.0); expect_eq "deploying the same tag again is fine" "$?" "0"
expect_eq "and alternates back to blue" "$(live_slot eu-1)/$(served_slot eu-1)" "blue/blue"

# ── C. a bad release rolls back ────────────────────────────────────────────
say "C. an unhealthy release is rolled back"
out=$(deploy eu-1 v1.2.0); expect_eq "exit 1: failed, previous restored" "$?" "1"
expect_contains "it says the previous release is still serving" "$out" "v1.1.0 is still serving"
expect_eq "current is still v1.1.0" "$(current eu-1)" "v1.1.0"
expect_eq "the container runs v1.1.0 again" "$(running_tag eu-1)" "v1.1.0"
expect_eq "and is healthy" "$(health eu-1)" "healthy"
expect_eq "the edge never left the live slot" "$(served_slot eu-1)" "$(live_slot eu-1)"
expect_eq "the failed slot is gone" "$(running "$(gw eu-1 "$([ "$(live_slot eu-1)" = blue ] && echo green || echo blue)")")" "0"

# ── D. dry run ─────────────────────────────────────────────────────────────
say "D. dry run"
out=$(deploy eu-1 v1.3.0 --dry-run); expect_eq "dry run exits 0" "$?" "0"
expect_contains "it says nothing changed" "$out" "Nothing was changed"
expect_eq "current is unchanged" "$(current eu-1)" "v1.1.0"
expect_eq "the running container is unchanged" "$(running_tag eu-1)" "v1.1.0"

# ── E. preflight: the new image cannot reach this cell's data plane ────────
say "E. preflight refuses when the data plane is unreachable"
out=$(TOPOLOGY="$WORK/topology-broken-data.yml" deploy eu-1 v1.3.0); expect_eq "exit 4: refused before anything changed" "$?" "4"
expect_contains "the reason is the preflight" "$out" "preflight failed"
expect_eq "current is unchanged" "$(current eu-1)" "v1.1.0"
expect_eq "the running container is unchanged and healthy" "$(running_tag eu-1)/$(health eu-1)" "v1.1.0/healthy"

# ── F. guards ──────────────────────────────────────────────────────────────
say "F. the server's .env is never replaced"
# a secret changed in GitHub does not reach the server: the release keeps what the server has and names the key
out=$(PLANE_MASTER_KEY=A-DIFFERENT-KEY-000 deploy eu-1 v1.3.0); expect_eq "a changed secret is kept, not applied" "$?" "0"
expect_contains "it names the key it kept" "$out" "PAWABASE_MASTER_KEY"
expect_absent "and prints no value" "$out" "A-DIFFERENT"
expect_eq "the server still has its own master key" "$(remote eu-1 "grep -c 'A-DIFFERENT' '$(appdir eu-1)/.env'" || true)" "0"
# a hand edit survives the next release
remote eu-1 "echo 'PAWABASE_LOG_LEVEL=debug' >> '$(appdir eu-1)/.env'"
out=$(deploy eu-1 v1.1.0); expect_eq "a hand-edited .env no longer blocks a release" "$?" "0"
expect_eq "and the edit is still there" "$(remote eu-1 "grep -c '^PAWABASE_LOG_LEVEL=debug' '$(appdir eu-1)/.env'" || true)" "1"
# --sync-env is the explicit opt-in to replace it; it still guards the master key
out=$(PLANE_MASTER_KEY=A-DIFFERENT-KEY-000 deploy eu-1 v1.3.0 --sync-env); expect_eq "--sync-env refuses to change the master key" "$?" "4"
expect_eq "nothing changed" "$(current eu-1)" "v1.1.0"
out=$(deploy eu-1 v1.3.0 --sync-env); expect_eq "--sync-env with the same secrets replaces the .env" "$?" "0"
expect_eq "and the hand edit is gone (the rendered one was installed)" "$(remote eu-1 "grep -c '^PAWABASE_LOG_LEVEL=debug' '$(appdir eu-1)/.env'" || true)" "0"
out=$(deploy eu-1 v1.1.0); expect_eq "back to v1.1.0 for the next section" "$?" "0"

# ── G. destructive migration: no automatic rollback ────────────────────────
say "G. a release marked destructive is left for a person"
out=$(deploy eu-1 v1.4.0); expect_eq "exit 3: left for a person" "$?" "3"
expect_contains "it explains why" "$out" "destructive migration"
expect_eq "current was not advanced" "$(current eu-1)" "v1.1.0"
out=$(deploy eu-1 v1.3.0); expect_eq "a fixed release then deploys over it" "$?" "0"
expect_eq "healthy again on v1.3.0" "$(running_tag eu-1)/$(health eu-1)" "v1.3.0/healthy"

# ── H. concurrent deploys ──────────────────────────────────────────────────
say "H. two deploys at once"
( deploy eu-1 v1.1.0 > "$WORK/c1.log"; echo $? > "$WORK/c1.rc" ) &
( sleep 1; deploy eu-1 v1.3.0 > "$WORK/c2.log"; echo $? > "$WORK/c2.rc" ) &
wait
rc1=$(cat "$WORK/c1.rc"); rc2=$(cat "$WORK/c2.rc")
if { [ "$rc1" = 0 ] && [ "$rc2" = 4 ]; } || { [ "$rc1" = 4 ] && [ "$rc2" = 0 ]; }; then ok "one deploy ran and the other was refused by the lock ($rc1/$rc2)"; else bad "expected one 0 and one 4, got $rc1 and $rc2"; fi

# ── K. no request fails while a release goes live ─────────────────────────
say "K. zero downtime: the edge answers every probe during a deploy"
rm -f "$WORK/stop" "$WORK/probe"
( n=0; f=0; while [ ! -f "$WORK/stop" ]; do code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 2 "http://127.0.0.1:$(port_of eu-1)/health"); n=$((n+1)); [ "$code" = 200 ] || f=$((f+1)); sleep 0.05; done; echo "$n $f" > "$WORK/probe" ) &
probe_pid=$!
sleep 1
before=$(live_slot eu-1); deploy eu-1 v1.1.0 >/dev/null; deploy eu-1 v1.3.0 >/dev/null; deploy eu-1 v1.2.0 >/dev/null   # two good releases and one that is rolled back
touch "$WORK/stop"; wait "$probe_pid"
read -r probes failed < "$WORK/probe"
[ "$probes" -gt 50 ] && ok "the probe made $probes requests across the deploys" || bad "the probe made only $probes requests"
expect_eq "and none of them failed" "$failed" "0"
expect_eq "the plane ends on v1.3.0" "$(current eu-1)/$(running_tag eu-1)" "v1.3.0/v1.3.0"

# ── I. cells are independent ───────────────────────────────────────────────
say "I. the second cell is independent"
# a plane from before blue/green: one gateway named `pawabase` on the gateway port
docker pull -q "$REPO:v1.0.0" >/dev/null
docker run -d --name legacy-ng-1 --network deploy-test -p 127.0.0.1:28080:8080 \
  --label com.docker.compose.project=pawabase-ng-1 --label com.docker.compose.service=pawabase "$REPO:v1.0.0" serve >/dev/null
sleep 2
out=$(deploy ng-1 v1.1.0); rc=$?; expect_eq "ng-1 first deploy (over a single-gateway plane) exits 0" "$rc" "0"; [ "$rc" = 0 ] || sed 's/^/    | /' <<<"$out"
expect_eq "the old single gateway is gone" "$(running legacy-ng-1)" "0"
expect_eq "the edge now serves the blue slot on its port" "$(served_slot ng-1)" "blue"
expect_eq "ng-1 runs v1.1.0, one worker" "$(running_tag ng-1)/$(docker ps --filter label=com.docker.compose.project=pawabase-ng-1 --filter label=com.docker.compose.service=worker -q | wc -l | tr -d ' ')" "v1.1.0/1"
before=$(running_tag ng-1)
deploy eu-1 v1.2.0 >/dev/null; expect_eq "a failed eu-1 release leaves ng-1 untouched" "$(running_tag ng-1)/$(health ng-1)" "$before/healthy"
expect_eq "ng-1 keeps its own current" "$(current ng-1)" "v1.1.0"
expect_contains "ng-1's .env points at ng-1's data server" "$(remote ng-1 "cat '$(appdir ng-1)/.env'")" "@10.9.1.5:6432"
expect_absent "and not at eu-1's" "$(remote ng-1 "cat '$(appdir ng-1)/.env'")" "10.9.0.5"

# ── J. the data server: rendering, derived firewall list, dry-run ───────────
say "J. data server (render and dry-run; the real bootstrap needs a host with systemd and iptables)"
denv=$(t render-data-env eu-1)
expect_contains "data env binds to this cell's data address" "$denv" "DATA_PLANE_BIND=10.9.0.5"
expect_contains "data env carries the cell's own core database settings" "$denv" "DATA_PLANE_CORE_DATABASE=pawabase_core"
al=$(t allowed-sources eu-1); expect_contains "the firewall list is this cell's API server" "$al" "10.9.0.4"
expect_absent "and not the other cell's" "$al" "10.9.1.4"
printf '%s\n' "$denv" > "$WORK/data.env"
if docker compose -f "$DEPLOY/data-plane/docker-compose.yml" --env-file "$WORK/data.env" config -q 2>"$WORK/cfg.err"; then ok "the data-plane compose file validates with the rendered settings"; else bad "data-plane compose does not validate: $(head -3 "$WORK/cfg.err")"; fi
out=$("$DEPLOY/bin/bootstrap-data.sh" eu-1 --dry-run 2>&1); rc=$?; expect_eq "data bootstrap dry run exits 0" "$rc" "0"; [ "$rc" = 0 ] || sed 's/^/    | /' <<<"$out"
expect_contains "it only prints what it would do" "$out" "would run"
expect_absent "and no secret reaches the log" "$out" "$SECRETS_RE"
out=$(unset DP_PG_ADMIN_PASSWORD; "$DEPLOY/bin/bootstrap-data.sh" eu-1 --dry-run 2>&1); expect_eq "a missing data secret is refused" "$?" "4"
expect_contains "and named" "$out" "DP_PG_ADMIN_PASSWORD"
expect_eq "the dry run created nothing on the data server" "$(remote eu-1 'ls /opt/pawabase-data 2>/dev/null | grep -v "^.bundle$" | wc -l | tr -d " "')" "0"

# ── result ─────────────────────────────────────────────────────────────────
say "result"
echo "  passed $PASS, failed $FAIL"
if [ "$FAIL" -gt 0 ]; then printf '  failed: %s\n' "${FAILED[@]}"; exit 1; fi
