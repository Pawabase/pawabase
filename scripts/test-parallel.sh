#!/usr/bin/env bash
# The whole server suite in parallel groups:  scripts/test-parallel.sh [groups]   (default 8)
#
# Files are dealt out by size so the groups take about as long, then each group's list is sorted. Sorting matters: pytest
# loses a folder's conftest fixtures for a file given after a file from another folder that came after the first one
# (tests/edge/a.py tests/test_openapi.py tests/edge/b.py leaves b.py without `gateway`), which looked like flaky errors.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
GROUPS_N="${1:-8}"
OUT="$(mktemp -d)"
i=0
for f in $(find tests -name 'test_*.py' -print0 | xargs -0 wc -l | grep -v ' total$' | sort -rn | awk '{print $2}'); do
  echo "$f" >> "$OUT/group-$((i % GROUPS_N)).lst"
  i=$((i + 1))
done
for list in "$OUT"/group-*.lst; do
  sort -o "$list" "$list"
  .venv/bin/pytest -q -p no:warnings -p no:cacheprovider -o faulthandler_timeout=300 $(cat "$list") > "${list%.lst}.log" 2>&1 &
done
wait
status=0
for log in "$OUT"/group-*.log; do
  echo "$(basename "$log" .log): $(tail -1 "$log")"
  grep -qE "^(FAILED|ERROR) " "$log" && status=1
done
grep -hE "^(FAILED|ERROR) " "$OUT"/group-*.log | sort
echo "logs: $OUT"
exit $status
