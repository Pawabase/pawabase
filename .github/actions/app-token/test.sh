#!/usr/bin/env bash
# Tests token.sh against a stand-in for GitHub's API (stub_github.py) with a real RSA key: the JWT is verified by the stub with the public key,
# so what is checked is what GitHub would check. Needs openssl, curl and python3.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=$(mktemp -d); STUB_PID=""
PASS=0 FAIL=0
cleanup() { [ -z "$STUB_PID" ] || kill "$STUB_PID" 2>/dev/null; rm -rf "$WORK"; }
trap cleanup EXIT
ok() { PASS=$((PASS+1)); printf '  ok   %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  FAIL %s\n' "$1"; }
eq() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (expected '$3', got '$2')"; fi; }
has() { if grep -q -- "$3" <<<"$2"; then ok "$1"; else bad "$1 (no '$3' in: $2)"; fi; }
lacks() { if grep -q -- "$3" <<<"$2"; then bad "$1 ('$3' leaked)"; else ok "$1"; fi; }

openssl genrsa -traditional -out "$WORK/app.pem" 2048 2>/dev/null || openssl genrsa -out "$WORK/app.pem" 2048 2>/dev/null
openssl rsa -in "$WORK/app.pem" -pubout -out "$WORK/pub.pem" 2>/dev/null
openssl genrsa -out "$WORK/other.pem" 2048 2>/dev/null
python3 "$HERE/stub_github.py" "$WORK/pub.pem" 12345 "$WORK/port" "$WORK/log" & STUB_PID=$!
for _ in $(seq 1 50); do [ -s "$WORK/port" ] && break; sleep 0.1; done
export GITHUB_API_URL="http://127.0.0.1:$(cat "$WORK/port")"
run() { env -u GITHUB_OUTPUT -u GITHUB_REPOSITORY -u INSTALLATION_ID -u OWNER -u REPOSITORY -u REPOSITORIES -u PERMISSIONS "$@" 2>&1; }
KEY=$(cat "$WORK/app.pem")

echo "generate"
out=$(run APP_ID=12345 APP_PRIVATE_KEY="$KEY" REPOSITORY=acme/shop "$HERE/token.sh"); eq "a token comes back for the repository's installation" "$(tail -1 <<<"$out")" "ghs_test0000"
has "the expiry is reported" "$out" "expires 2099-01-01T01:00:00Z"
has "the stub saw a request with this tool's user agent" "$(cat "$WORK/log")" "pawabase-app-token"

oneline=$(printf '%s' "$KEY" | awk '{printf "%s\\n", $0}')
out=$(run APP_ID=12345 APP_PRIVATE_KEY="$oneline" REPOSITORY=acme/shop "$HERE/token.sh"); eq "a key pasted onto one line (literal \\n) works" "$(tail -1 <<<"$out")" "ghs_test0001"

out=$(run APP_ID=12345 APP_PRIVATE_KEY="$KEY" INSTALLATION_ID=42 "$HERE/token.sh"); eq "an installation id skips the lookup" "$(tail -1 <<<"$out")" "ghs_test0002"
lacks "and no lookup was made" "$(tail -1 "$WORK/log")" "/repos/"

: > "$WORK/log"
run APP_ID=12345 APP_PRIVATE_KEY="$KEY" REPOSITORY=acme/shop REPOSITORIES="acme/kit, shop" PERMISSIONS="contents=read,packages=read,metadata" "$HERE/token.sh" >/dev/null
request=$(grep access_tokens "$WORK/log" | tail -1)
has "repositories are sent as plain names" "$request" '"repositories": \["kit", "shop"\]'
has "permissions are sent with their levels" "$request" '"contents": "read", "packages": "read", "metadata": "read"'
: > "$WORK/log"
run APP_ID=12345 APP_PRIVATE_KEY="$KEY" REPOSITORY=acme/shop "$HERE/token.sh" >/dev/null
has "without limits the whole installation's access is asked for" "$(grep access_tokens "$WORK/log" | tail -1)" '"body": {}'

echo "inside Actions"
: > "$WORK/gh_out"
out=$(run GITHUB_OUTPUT="$WORK/gh_out" APP_ID=12345 APP_PRIVATE_KEY="$KEY" REPOSITORY=acme/shop "$HERE/token.sh")
has "the token is masked in the log" "$out" "::add-mask::ghs_test"
lacks "and is not printed as a plain line" "$(grep -v '^::add-mask::' <<<"$out")" "ghs_test"
has "it is written to GITHUB_OUTPUT" "$(cat "$WORK/gh_out")" "^token=ghs_test"
has "with its expiry" "$(cat "$WORK/gh_out")" "^expires_at=2099"

echo "revoke"
token=$(run APP_ID=12345 APP_PRIVATE_KEY="$KEY" REPOSITORY=acme/shop "$HERE/token.sh" | tail -1)
out=$(run APP_TOKEN="$token" "$HERE/token.sh" revoke); has "a token is revoked" "$out" "revoked"
out=$(run APP_TOKEN="$token" "$HERE/token.sh" revoke); has "revoking again is harmless" "$out" "already expired or revoked"
eq "revoke with no token does nothing" "$(run "$HERE/token.sh" revoke | tail -1)" "app-token: nothing to revoke"

echo "refusals"
out=$(run APP_PRIVATE_KEY="$KEY" REPOSITORY=acme/shop "$HERE/token.sh"); has "a missing APP_ID is named" "$out" "APP_ID is not set"
out=$(run APP_ID=12345 REPOSITORY=acme/shop "$HERE/token.sh"); has "a missing key is named" "$out" "APP_PRIVATE_KEY is not set"
out=$(run APP_ID=12345 APP_PRIVATE_KEY="not a key" REPOSITORY=acme/shop "$HERE/token.sh"); has "garbage is not accepted as a key" "$out" "not a valid RSA private key"
lacks "and is not echoed" "$out" "not a key"
out=$(run APP_ID=12345 APP_PRIVATE_KEY="$(cat "$WORK/other.pem")" REPOSITORY=acme/shop "$HERE/token.sh"); has "a key that is not the App's is explained" "$out" "rejected the App's JWT"
out=$(run APP_ID=99999 APP_PRIVATE_KEY="$KEY" REPOSITORY=acme/shop "$HERE/token.sh"); has "a wrong APP_ID is explained" "$out" "rejected the App's JWT"
out=$(run APP_ID=12345 APP_PRIVATE_KEY="$KEY" REPOSITORY=acme/other "$HERE/token.sh"); has "an App that is not installed there says so" "$out" "not installed on acme/other"
out=$(run APP_ID=12345 APP_PRIVATE_KEY="$KEY" "$HERE/token.sh"); has "no place to look is explained" "$out" "say where the App is installed"
out=$(run APP_ID=12345 APP_PRIVATE_KEY="$KEY" REPOSITORY=acme/shop PERMISSIONS="dangerous=write" "$HERE/token.sh"); has "a permission the App lacks is explained" "$out" "not be granted to the App"
out=$(run APP_ID=12345 APP_PRIVATE_KEY="$KEY" "$HERE/token.sh" nonsense); has "an unknown mode is refused" "$out" "unknown mode"
lacks "no failure ever prints the private key" "$(printf '%s' "$out")" "BEGIN RSA PRIVATE KEY"

echo; echo "passed $PASS, failed $FAIL"
[ "$FAIL" = 0 ]
