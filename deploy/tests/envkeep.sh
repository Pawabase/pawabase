#!/usr/bin/env bash
# The server's .env is never replaced: a release keeps every value, adds only the keys that are missing, and reports differences by name.
# Needs no Docker or ssh: it runs the merge function of remote/deploy-plane.sh on sample files.
set -Eeuo pipefail
HERE=$(cd "$(dirname "$0")/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
pass=0 failed=0
ok() { pass=$((pass+1)); printf '  ok   %s\n' "$1"; }; bad() { failed=$((failed+1)); printf '  FAIL %s\n' "$1"; }
sed -n '/^merge_env() {/,/^}/p' "$HERE/remote/deploy-plane.sh" > "$T/fn.sh"
sed -n '/^env_keys_diff() {/,/^}/p;/^env_get() {/p' "$HERE/remote/deploy-plane.sh" >> "$T/fn.sh"
printf 'A=1\nPAWABASE_STUDIO_ORIGINS=https://hand.example\nPAWABASE_MASTER_KEY=server-key' > "$T/server.env"   # hand-edited, no final newline
printf 'A=2\nPAWABASE_STUDIO_ORIGINS=https://dashboard.pawabase.com\nPAWABASE_MASTER_KEY=github-key\nNEWKEY=on\nB=3\n' > "$T/rendered.env"
cp "$T/server.env" "$T/before.env"
bash -c "source '$T/fn.sh'; merge_env '$T/server.env' '$T/rendered.env' '$T/out.env'"
grep -qx 'A=1' "$T/out.env" && grep -qx 'PAWABASE_STUDIO_ORIGINS=https://hand.example' "$T/out.env" && grep -qx 'PAWABASE_MASTER_KEY=server-key' "$T/out.env" && ok "every value the server has is kept" || bad "a server value changed"
grep -qx 'NEWKEY=on' "$T/out.env" && grep -qx 'B=3' "$T/out.env" && ok "keys the server lacked are added" || bad "a missing key was not added"
! grep -q 'github-key\|dashboard.pawabase.com\|A=2' "$T/out.env" && ok "no rendered value replaced a server one" || bad "a rendered value leaked in"
cmp -s "$T/server.env" "$T/before.env" && ok "the server's own file is not modified by the merge" || bad "the input file changed"
report=$(bash -c "source '$T/fn.sh'; env_keys_diff '$T/server.env' '$T/rendered.env'")
grep -q '~ PAWABASE_MASTER_KEY' <<<"$report" && ! grep -q 'server-key\|github-key' <<<"$report" && ok "differences are reported by name, never by value" || bad "the report is wrong or leaks a value"
bash -c "source '$T/fn.sh'; merge_env '$T/out.env' '$T/rendered.env' '$T/again.env'"; cmp -s "$T/out.env" "$T/again.env" && ok "merging twice changes nothing more" || bad "a second merge changed the file"
echo "$pass passed, $failed failed"; [ "$failed" = 0 ]
