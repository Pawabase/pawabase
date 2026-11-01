#!/usr/bin/env bash
# Tests deploying by TAG from source: the plane fetches the git tag, builds it on the server and switches to it (no image registry anywhere).
# Docker only: one fake API server reached with an SSH key; the "repository" is a local bare git repo with tags v1.0.0 ... that the server fetches.
#   deploy/tests/source.sh
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
DEPLOY=$(cd "$HERE/.." && pwd)
WORK=$(cd "$(mktemp -d)" && pwd -P); PASS=0 FAIL=0
cleanup() { docker ps -aq --filter label=com.docker.compose.project=pawabase-src-1 | xargs docker rm -f >/dev/null 2>&1; docker network ls --format '{{.Name}}' | grep -E 'pawabase-src-1|^src-net$' | xargs docker network rm >/dev/null 2>&1; docker rm -f src-1 >/dev/null 2>&1; docker rmi -f $(docker images -q 'pawabase-srctest' 2>/dev/null) >/dev/null 2>&1; rm -rf "$WORK"; }
trap cleanup EXIT
ok() { PASS=$((PASS+1)); printf '  ok   %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  FAIL %s\n' "$1"; }
eq() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (expected '$3', got '$2')"; fi; }
has() { if grep -q -- "$3" <<<"$2"; then ok "$1"; else bad "$1 (no '$3' in: $(head -c 400 <<<"$2"))"; fi; }
lacks() { if grep -q -- "$3" <<<"$2"; then bad "$1 ('$3' leaked)"; else ok "$1"; fi; }

# a person's SSH setup in a home of its own (ssh takes its home from the system, so a shim points it at the test's config)
export HOME="$WORK/home"; mkdir -p "$HOME/.ssh" "$WORK/shim"; chmod 700 "$HOME/.ssh"
ssh-keygen -q -t ed25519 -N "" -f "$HOME/.ssh/id_ed25519" -C test
printf 'Host 127.0.0.1\n    IdentityFile %s/.ssh/id_ed25519\n    IdentitiesOnly yes\n    UserKnownHostsFile %s/.ssh/known_hosts\n' "$HOME" "$HOME" > "$HOME/.ssh/config"
REAL_SSH=$(command -v ssh); printf '#!/bin/sh\nexec "%s" -F "%s/.ssh/config" "$@"\n' "$REAL_SSH" "$HOME" > "$WORK/shim/ssh"; chmod +x "$WORK/shim/ssh"
export PATH="$WORK/shim:$PATH"

# the "repository": a source tree with the fake Pawabase, one tag per release. v1.2.0 starts but is not healthy; v1.4.0 is not healthy and says it has a destructive migration.
REPO="$WORK/repo"; mkdir -p "$REPO"; cp -r "$HERE/fake-pawabase/pawabase_server" "$REPO/"
cat > "$REPO/Dockerfile" <<'DOCKER'
FROM python:3.12-alpine
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1
WORKDIR /app
COPY pawabase_server /app/pawabase_server
COPY health /app/health
EXPOSE 8080 8090
HEALTHCHECK --interval=2s --timeout=2s --start-period=1s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)"
ENTRYPOINT ["python", "-m", "pawabase_server"]
CMD ["serve"]
DOCKER
git -C "$REPO" init -q -b main && git -C "$REPO" config user.email t@t.t && git -C "$REPO" config user.name t
release() { # tag health [message]
  echo "$2" > "$REPO/health"; git -C "$REPO" add -A && git -C "$REPO" commit -q -m "release $1" --allow-empty
  git -C "$REPO" tag -a "$1" -m "${3:-release $1}"
}
release v1.0.0 ok; release v1.1.0 ok; release v1.2.0 bad; release v1.3.0 ok; release v1.4.0 bad "bad one [destructive-migration]"; release v1.5.0 ok
git clone -q --bare "$REPO" "$WORK/repo.git"

docker network create src-net >/dev/null 2>&1
docker build -q -t fake-server "$HERE/fake-server" >/dev/null || { echo "cannot build the fake server"; exit 1; }
mkdir -p "$WORK/app" && chmod 777 "$WORK/app"
docker run -d --name src-1 --network src-net -p 127.0.0.1:2501:22 -v "$WORK/app:$WORK/app" -v /var/run/docker.sock:/var/run/docker.sock -v "$HOME/.ssh/id_ed25519.pub:/authorized_keys:ro" fake-server >/dev/null
docker cp "$WORK/repo.git" src-1:/srv-repo.git && docker exec -u root src-1 sh -c 'chown -R deploy: /srv-repo.git' && sleep 2

cat > "$WORK/topology.yml" <<YAML
cells:
  src-1:
    api: { host: 127.0.0.1, port: 2501, user: deploy, dir: $WORK/app, project: pawabase-src-1, url: https://api.example.test, agent_url: https://agent.example.test, studio_origin: https://cloud.example.test, gateway_port: 38080, agent_port: 38090, workers: 1 }
    data: { host: 10.9.0.5, allow_from: [10.9.0.4], sslmode: require }
YAML
export TOPOLOGY="$WORK/topology.yml" SSH_LOCAL=1
export PLANE_INTERNAL_SECRET=INTERNAL-sekret-111 PLANE_JWT_SECRET=JWT-sekret-222 PLANE_MASTER_KEY=MASTER-sekret-333 STUDIO_SECRET=STUDIO-sekret-444
export AGENT_SEED=SEED-sekret-555 AGENT_ADMIN_PASSWORD=ADMINPW-sekret-666 CORE_DB_PASSWORD=COREPW-sekret-777 DP_REDIS_PASSWORD=REDISPW-sekret-888 DP_MINIO_ROOT_PASSWORD=MINIOPW-sekret-999
# a name of its own, and no cache pruning: this test runs against the host Docker, which holds other people's images
export IMAGE_REPO=pawabase-srctest PAWABASE_NO_PRUNE=" " GIT_REPO=acme/pawabase GIT_URL=/srv-repo.git GIT_TOKEN="ghs_TOKEN$RANDOM$RANDOM-must-not-leak" PAWABASE_DRAIN=2
deploy() { "$DEPLOY/bin/deploy-cell.sh" src-1 "$@" --no-public-check 2>&1; }
remote() { ssh -p 2501 -o BatchMode=yes -o StrictHostKeyChecking=accept-new deploy@127.0.0.1 "$@"; }
current() { remote "cat '$WORK/app/.deploy/current' 2>/dev/null" || true; }
slot() { remote "cat '$WORK/app/.deploy/slot' 2>/dev/null" || true; }
running_tag() { docker inspect --format '{{.Config.Image}}' "pawabase-src-1-gateway-$(slot)-1" 2>/dev/null | sed 's/.*://'; }
health() { docker inspect --format '{{.State.Health.Status}}' "pawabase-src-1-gateway-$(slot)-1" 2>/dev/null; }

echo "first deploy: the server fetches the tag and builds it"
out=$(deploy v1.0.0); rc=$?; eq "it succeeds" "$rc" "0"; [ "$rc" = 0 ] || sed 's/^/    | /' <<<"$out"
has "it says it fetched the tag" "$out" "fetching tag v1.0.0 of acme/pawabase"
has "and built it on the server" "$out" "building pawabase-srctest:v1.0.0 from the tag"
lacks "no image was pulled" "$out" "pulling"
eq "the plane runs v1.0.0" "$(running_tag)/$(current)" "v1.0.0/v1.0.0"
eq "and is healthy" "$(health)" "healthy"
eq "the image has the local name, no registry in it" "$(docker images --format '{{.Repository}}:{{.Tag}}' pawabase-srctest | grep -c '^pawabase-srctest:v1.0.0$')" "1"

echo "the token"
lacks "never reaches the log" "$out" "$GIT_TOKEN"
eq "is not left on the server" "$(remote "grep -rIl -- '$GIT_TOKEN' '$WORK/app' 2>/dev/null | wc -l" | tr -d ' ')" "0"
eq "the token file is deleted" "$(remote "find '$WORK/app' -name git-token | wc -l" | tr -d ' ')" "0"
eq "the fetch left no credentials in the repository's config" "$(remote "grep -c -i 'token\|password\|x-access' '$WORK/app/.deploy/src/v1.0.0/.git/config'" | tr -d ' ')" "0"
eq "and no askpass helper" "$(remote "ls '$WORK/app/.deploy' | grep -c askpass" | tr -d ' ')" "0"

echo "upgrade, rollback, refusals"
out=$(deploy v1.1.0); eq "an upgrade succeeds" "$?" "0"; eq "on the other slot" "$(running_tag)/$(slot)" "v1.1.0/green"
out=$(deploy v1.2.0); rc=$?; eq "an unhealthy tag fails with the old one restored (exit 1)" "$rc" "1"
eq "the old release is still serving" "$(running_tag)/$(health)/$(current)" "v1.1.0/healthy/v1.1.0"
out=$(deploy v9.9.9); rc=$?; eq "a tag that does not exist is refused before anything changes (exit 4)" "$rc" "4"; has "and says which tag" "$out" "cannot fetch tag v9.9.9"
eq "nothing changed" "$(running_tag)/$(current)" "v1.1.0/v1.1.0"
out=$(deploy v1.4.0); rc=$?; eq "an unhealthy tag marked destructive is left for a person (exit 3)" "$rc" "3"; has "and says why" "$out" "destructive migration"
out=$(deploy v1.3.0); eq "a good tag then deploys over it" "$?" "0"; eq "now on v1.3.0" "$(running_tag)/$(health)" "v1.3.0/healthy"
out=$(deploy v1.5.0); eq "another deploy" "$?" "0"
eq "only the last three builds are kept" "$(remote "ls '$WORK/app/.deploy/src' | wc -l" | tr -d ' ')" "3"

echo; echo "passed $PASS, failed $FAIL"
[ "$FAIL" = 0 ]
