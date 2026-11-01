#!/usr/bin/env bash
# Runs inside the client container of jump.sh.
set -uo pipefail
DEPLOY=/repo/deploy
WORK=$(mktemp -d)
PASS=0 FAIL=0
ok() { PASS=$((PASS+1)); printf '  ok   %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  FAIL %s\n' "$1"; }
eq() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (expected '$3', got '$2')"; fi; }
has() { if grep -q -- "$3" <<<"$2"; then ok "$1"; else bad "$1 (no '$3' in: $(head -c 300 <<<"$2"))"; fi; }
lacks() { if grep -q -- "$3" <<<"$2"; then bad "$1 ('$3' leaked)"; else ok "$1"; fi; }

# the host keys (as `ssh-keyscan` would write them), passed in by jump.sh
printf '%s\n' "$HOSTKEY_API" > "$WORK/api.hosts"; printf '%s\n' "$HOSTKEY_DATA" > "$WORK/data.hosts"
[ -s "$WORK/api.hosts" ] && [ -s "$WORK/data.hosts" ] && ok "host keys of both servers are known" || { bad "no host keys"; exit 1; }

topology() { # ssh_via
cat > "$WORK/topology.yml" <<YAML
cells:
  priv-1:
    api: { host: jump-api, url: https://api.example.test, agent_url: https://agent.example.test, studio_origin: https://cloud.example.test, gateway_port: 8080 }
    data: { host: jump-data, ssh_host: jump-data, allow_from: [10.0.0.4], ssh_via: "$1" }
YAML
}
export TOPOLOGY="$WORK/topology.yml"
export DP_PG_ADMIN_PASSWORD=a DP_PGBOUNCER_PASSWORD=b DP_MINIO_ROOT_PASSWORD=c DP_REDIS_PASSWORD=d CORE_DB_PASSWORD=e AGENT_ADMIN_PASSWORD=f
export DATA_SSH_PASSWORD="$PW_DATA" DATA_SSH_KNOWN_HOSTS="$(cat "$WORK/data.hosts")"
bootstrap() { "$DEPLOY/bin/bootstrap-data.sh" priv-1 --dry-run 2>&1; }

echo "the secrets a jump needs"
topology api
out=$(python3 "$DEPLOY/lib/topology.py" --file "$TOPOLOGY" secrets priv-1 --side data); has "a jumped cell also needs the API server's login" "$out" "JUMP_SSH_PASSWORD"
topology ""
out=$(python3 "$DEPLOY/lib/topology.py" --file "$TOPOLOGY" secrets priv-1 --side data); case "$out" in *JUMP_*) bad "a direct cell asks for jump secrets" ;; *) ok "a direct cell does not" ;; esac
topology bogus; python3 "$DEPLOY/lib/topology.py" --file "$TOPOLOGY" validate >/dev/null 2>&1; eq "an unknown ssh_via is refused" "$?" "2"

echo "without a jump the data server is unreachable"
topology ""
out=$(bootstrap); rc=$?; [ "$rc" != 0 ] && ok "a direct connection fails (no route to the private network)" || bad "reached the data server directly: the test network is not isolated"

echo "through the API server"
topology api
out=$(JUMP_SSH_PASSWORD="$PW_API" JUMP_SSH_KNOWN_HOSTS="$(cat "$WORK/api.hosts")" bootstrap); rc=$?
eq "the dry run reaches the data server and finishes" "$rc" "0"; [ "$rc" = 0 ] || sed 's/^/    | /' <<<"$out"
has "it ran on the data server" "$out" "would run"
lacks "neither password reaches the log" "$out" "$PW_API"; lacks "nor the data server's" "$out" "$PW_DATA"
out=$(JUMP_SSH_PASSWORD="$PW_API" JUMP_SSH_KNOWN_HOSTS="$(cat "$WORK/api.hosts")" DATA_SSH_PASSWORD="wrong-data-password" bootstrap); rc=$?
[ "$rc" != 0 ] && ok "a wrong data-server password is refused after the hop" || bad "wrong data password accepted"
out=$(JUMP_SSH_PASSWORD="wrong-api-password" JUMP_SSH_KNOWN_HOSTS="$(cat "$WORK/api.hosts")" bootstrap); rc=$?
[ "$rc" != 0 ] && ok "a wrong API-server password stops it at the first hop" || bad "wrong jump password accepted"
out=$(JUMP_SSH_PASSWORD="$PW_API" JUMP_SSH_KNOWN_HOSTS="$(sed 's/^jump-data/jump-api/' "$WORK/data.hosts")" bootstrap); rc=$?
[ "$rc" != 0 ] && ok "a host key for the jump server that is not its own is refused" || bad "accepted a wrong jump host key"
out=$(bootstrap); rc=$?; eq "missing jump secrets are refused" "$rc" "4"; has "and named" "$out" "JUMP_SSH_PASSWORD"

echo; echo "passed $PASS, failed $FAIL"
[ "$FAIL" = 0 ]
