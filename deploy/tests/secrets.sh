#!/usr/bin/env bash
# Tests deploy/bin/generate-secrets.sh against a stand-in for the `gh` CLI that keeps secrets in a directory (one file per environment secret).
# No network, no Docker. Needs bash, openssl and python3 with pyyaml.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
DEPLOY=$(cd "$HERE/.." && pwd)
WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT
PASS=0 FAIL=0
ok() { PASS=$((PASS+1)); printf '  ok   %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  FAIL %s\n' "$1"; }
eq() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (expected '$3', got '$2')"; fi; }
has() { if grep -q -- "$3" <<<"$2"; then ok "$1"; else bad "$1 (no '$3' in: $2)"; fi; }
lacks() { if grep -q -- "$3" <<<"$2"; then bad "$1 ('$3' leaked)"; else ok "$1"; fi; }

mkdir -p "$WORK/bin" "$WORK/store"
cat > "$WORK/bin/gh" <<'GH'
#!/usr/bin/env bash
# fake gh: `gh secret list --env E ...` and `gh secret set NAME --env E ...` over $FAKE_GH_STORE/<env>/<NAME>
[ "$1" = secret ] || { echo "fake gh: unsupported $*" >&2; exit 2; }
action=$2; shift 2
name=""; env=""
[ "$action" = set ] && { name=$1; shift; }
while [ $# -gt 0 ]; do case $1 in --env) env=$2; shift 2 ;; --repo|--json|--jq) shift 2 ;; *) shift ;; esac; done
[ -d "$FAKE_GH_STORE/$env" ] || { echo "HTTP 404: Not Found (environment $env)" >&2; exit 1; }
case $action in
  list) ls "$FAKE_GH_STORE/$env" ;;
  set) cat > "$FAKE_GH_STORE/$env/$name"; echo "set $name in $env" >> "$FAKE_GH_STORE/calls.log" ;;
esac
GH
chmod +x "$WORK/bin/gh"
export PATH="$WORK/bin:$PATH" FAKE_GH_STORE="$WORK/store" GH_REPO=acme/pawabase GH_TOKEN=app-token
cat > "$WORK/topology.yml" <<'YAML'
cells:
  ng-1:
    api: { host: 10.0.0.4, url: https://api.example.test, agent_url: https://agent.example.test, studio_origin: https://cloud.example.test, gateway_port: 8080 }
    data: { host: 10.0.0.5, allow_from: [10.0.0.4] }
YAML
export TOPOLOGY="$WORK/topology.yml"
gen() { "$DEPLOY/bin/generate-secrets.sh" ng-1 "$@" 2>&1; }
secret() { cat "$WORK/store/$1/$2" 2>/dev/null; }
reset() { rm -rf "$WORK/store"; mkdir -p "$WORK/store/ng-1" "$WORK/store/ng-1-data"; : > "$WORK/store/calls.log"; }

echo "what is generated"
plan=$(python3 "$DEPLOY/lib/topology.py" --file "$TOPOLOGY" generated ng-1)
names=$(python3 -c 'import json,sys; print(" ".join(r["name"] for r in json.load(sys.stdin)))' <<<"$plan")
# everything a tag deploy needs that is not a login must be something the pipeline can make
needed=$(python3 - <<PY
import sys; sys.path.insert(0, "$DEPLOY/lib")
import topology as t
print(" ".join(n for n in t.API_SECRETS + t.DATA_SECRETS if n not in t.GENERATED and not n.startswith(("SSH_", "DATA_SSH_"))))
PY
)
eq "every non-login secret is generated" "$needed" ""
has "the database password goes to both servers" "$plan" '"name": "CORE_DB_PASSWORD", "bytes": 20, "environments": \["ng-1", "ng-1-data"\]'
has "the Postgres admin password goes only to the data server" "$plan" '"name": "DP_PG_ADMIN_PASSWORD", "bytes": 32, "environments": \["ng-1-data"\]'
lacks "no SSH login is generated" "$names" "SSH"

echo "first run"
reset
out=$(gen); rc=$?; eq "it succeeds" "$rc" "0"
eq "every API-side secret exists" "$(ls "$WORK/store/ng-1" | wc -l | tr -d ' ')" "9"
eq "every data-side secret exists" "$(ls "$WORK/store/ng-1-data" | wc -l | tr -d ' ')" "6"
for shared in CORE_DB_PASSWORD AGENT_ADMIN_PASSWORD DP_REDIS_PASSWORD DP_MINIO_ROOT_PASSWORD; do
  eq "$shared is the same value on both servers" "$(secret ng-1 $shared)" "$(secret ng-1-data $shared)"
done
eq "the master key is 64 hex characters" "$(secret ng-1 PLANE_MASTER_KEY | grep -cE '^[0-9a-f]{64}$')" "1"
eq "the agent seed is 48" "$(secret ng-1 AGENT_SEED | grep -cE '^[0-9a-f]{48}$')" "1"
eq "the database password is 40" "$(secret ng-1 CORE_DB_PASSWORD | grep -cE '^[0-9a-f]{40}$')" "1"
distinct=$(for f in "$WORK"/store/ng-1/*; do cat "$f"; echo; done | sort | uniq -d | wc -l | tr -d ' ')
eq "no two secrets share a value" "$distinct" "0"
leaked=0; for f in "$WORK"/store/*/*; do [ -f "$f" ] && grep -qF -- "$(cat "$f")" <<<"$out$(cat "$WORK/store/calls.log")" && leaked=1; done
eq "no value reached the output or the call log" "$leaked" "0"
has "the summary says what was created" "$out" "created: 11"

echo "second run"
before=$(cat "$WORK"/store/ng-1/* "$WORK"/store/ng-1-data/* | shasum | cut -d' ' -f1)
: > "$WORK/store/calls.log"
out=$(gen); rc=$?; eq "it succeeds" "$rc" "0"
eq "nothing was written" "$(wc -l < "$WORK/store/calls.log" | tr -d ' ')" "0"
eq "no value changed" "$(cat "$WORK"/store/ng-1/* "$WORK"/store/ng-1-data/* | shasum | cut -d' ' -f1)" "$before"
has "it says so" "$out" "created: 0"

echo "a secret someone set by hand is kept"
reset; printf 'mine' > "$WORK/store/ng-1/PLANE_MASTER_KEY"
gen >/dev/null; eq "the master key is untouched" "$(secret ng-1 PLANE_MASTER_KEY)" "mine"
eq "the rest were made" "$(ls "$WORK/store/ng-1" | wc -l | tr -d ' ')" "9"

echo "a shared secret on only one server cannot be copied"
reset; printf 'only-here' > "$WORK/store/ng-1/CORE_DB_PASSWORD"
out=$(gen); rc=$?; eq "it fails" "$rc" "1"
has "it names the secret and where it is missing" "$out" "CORE_DB_PASSWORD (set in ng-1, missing in ng-1-data)"
eq "the existing value is untouched" "$(secret ng-1 CORE_DB_PASSWORD)" "only-here"
eq "the others were still made" "$(ls "$WORK/store/ng-1-data" | wc -l | tr -d ' ')" "5"

echo "dry run"
reset
out=$(gen --dry-run); rc=$?; eq "it succeeds" "$rc" "0"
eq "it writes nothing" "$(ls "$WORK/store/ng-1" "$WORK/store/ng-1-data" | grep -c .)" "2"
has "it lists what it would make" "$out" "would create: 11"

echo "refusals"
rm -rf "$WORK/store/ng-1-data"
out=$(gen); rc=$?; eq "a missing environment fails" "$rc" "4"
has "and says how to fix it" "$out" "Create the environment"
out=$(env -u GH_REPO -u GITHUB_REPOSITORY "$DEPLOY/bin/generate-secrets.sh" ng-1 2>&1); eq "no repository is refused" "$?" "4"

echo; echo "passed $PASS, failed $FAIL"
[ "$FAIL" = 0 ]
