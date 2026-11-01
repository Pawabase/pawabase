#!/usr/bin/env bash
# Runs inside the "runner" container of ci-ssh.sh.
set -uo pipefail
DEPLOY=/repo/deploy
WORK=$(mktemp -d); PASS=0 FAIL=0
ok() { PASS=$((PASS+1)); printf '  ok   %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  FAIL %s\n' "$1"; }
eq() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (expected '$3', got '$2')"; fi; }
has() { if grep -q -- "$3" <<<"$2"; then ok "$1"; else bad "$1 (no '$3' in: $(head -c 300 <<<"$2"))"; fi; }
lacks() { if grep -q -- "$3" <<<"$2"; then bad "$1 ('$3' leaked)"; else ok "$1"; fi; }

cat > "$WORK/topology.yml" <<'YAML'
cells:
  lagos:
    api: { host: ci-api, user: deploy, url: https://ci-api, agent_url: https://ci-api:8443, studio_origin: https://cloud.example.test }
    data: { host: ci-data, user: deploy, ssh_via: api, ssh_key_on_api: "~/keypair.pem" }
YAML
export TOPOLOGY="$WORK/topology.yml" RUNNER_TEMP="$WORK"
RUNNER_KEY=$(cat /keys/runner)

setup() { # [key] [known_hosts]  -> prints the shell lines to eval
  SSH_PRIVATE_KEY="${1:-$RUNNER_KEY}" SSH_KNOWN_HOSTS="${2:-}" "$DEPLOY/ci/ssh-setup.sh" lagos 2>"$WORK/setup.err"
}

echo "the runner's access"
eval "$(setup)"; rc=$?
has "ssh-setup reports both servers" "$(cat "$WORK/setup.err")" "deploy@ci-api and, through it, deploy@ci-data"
has "without a pinned host key it says it trusts the first one" "$(cat "$WORK/setup.err")" "trusted on first use"
eq "the stand-in ssh is the one used" "$(command -v ssh | grep -c pawabase-ssh)" "1"
lacks "the private key is not printed" "$(cat "$WORK/setup.err")" "BEGIN OPENSSH"

echo "reaching the servers"
api=$(ssh -p 22 deploy@ci-api 'hostname'); data=$(ssh -p 22 deploy@ci-data 'hostname')
[ -n "$api" ] && [ -n "$data" ] && [ "$api" != "$data" ] && ok "the API server and the data server are different machines ($api, $data)" || bad "hostnames: '$api' '$data'"
eq "the data server is reached THROUGH the API server" "$(ssh -p 22 deploy@ci-data 'echo $SSH_CLIENT | cut -d" " -f1' | grep -c .)" "1"
eq "input passes through both hops" "$(echo piped | ssh -p 22 deploy@ci-data 'cat')" "piped"
eq "quotes and && survive both shells" "$(ssh -p 22 deploy@ci-data "set -e; mkdir -p /tmp/x && echo 'a b' > /tmp/x/f && cat /tmp/x/f")" "a b"
eq "a failing command reports its failure" "$(ssh -p 22 deploy@ci-data 'exit 7'; echo $?)" "7"
eq "a tarball streams through (as the deploy bundle does)" "$(printf 'hello' | tar -c -f - --files-from /dev/null 2>/dev/null; mkdir -p "$WORK/t" && echo data > "$WORK/t/f" && tar -C "$WORK/t" -czf - . | ssh -p 22 deploy@ci-data 'mkdir -p /tmp/untar && tar -xz -C /tmp/untar && cat /tmp/untar/f')" "data"

echo "the Bootstrap workflow's data step, end to end"
export UP_SECRETS_FROM_ENV=1 DP_PG_ADMIN_PASSWORD=a DP_PGBOUNCER_PASSWORD=b DP_MINIO_ROOT_PASSWORD=c DP_REDIS_PASSWORD=d CORE_DB_PASSWORD=e AGENT_ADMIN_PASSWORD=f
out=$("$DEPLOY/bin/up.sh" lagos data --dry-run --skip-prepare 2>&1); rc=$?
eq "a dry run of the data plane reaches the private server and finishes" "$rc" "0"; [ "$rc" = 0 ] || sed 's/^/    | /' <<<"$out"
has "it worked out which address the API server connects from" "$out" "will accept connections from"
has "and which address the data services listen on" "$out" "will listen on"
has "it ran on the data server" "$out" "would run"
lacks "no secret reached the log" "$out" "$CORE_DB_PASSWORD$DP_REDIS_PASSWORD"
out=$(env -u CORE_DB_PASSWORD "$DEPLOY/bin/up.sh" lagos data --dry-run --skip-prepare 2>&1); rc=$?
eq "a missing secret is refused" "$rc" "1"; has "and named" "$out" "CORE_DB_PASSWORD"

echo "refusals"
eval "$(setup "$(cat /keys/other)")"
out=$(ssh -p 22 deploy@ci-api hostname 2>&1); rc=$?
[ "$rc" != 0 ] && ok "a key the API server does not know is refused" || bad "stranger's key accepted"
KH=$(ssh-keyscan -H ci-api 2>/dev/null)
eval "$(setup "$RUNNER_KEY" "$KH")"
eq "with the right host key pinned it works" "$(ssh -p 22 deploy@ci-api 'echo ok')" "ok"
has "and it no longer warns about trust on first use" "$(cat "$WORK/setup.err")" "ssh ready"
lacks "(no warning)" "$(cat "$WORK/setup.err")" "trusted on first use"
eval "$(setup "$RUNNER_KEY" "ci-api $(cut -d' ' -f1,2 /keys/other.pub)")"
out=$(ssh -p 22 deploy@ci-api 'echo ok' 2>&1); rc=$?
[ "$rc" != 0 ] && ok "a different host key than the pinned one is refused" || bad "wrong pinned host key accepted"
out=$(SSH_PRIVATE_KEY="not a key" "$DEPLOY/ci/ssh-setup.sh" lagos 2>&1); rc=$?
eq "garbage is not accepted as the key" "$rc" "1"; has "and says so" "$out" "not a valid private key"

echo; echo "passed $PASS, failed $FAIL"
[ "$FAIL" = 0 ]
