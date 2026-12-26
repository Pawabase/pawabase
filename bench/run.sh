#!/bin/sh
# Asks both for the same things, in turns, and prints answers a second. Needs `oha`.
cd "$(dirname "$0")" && cargo build --release -q || exit 1
bin=${CARGO_TARGET_DIR:-target}/release
"$bin/with_ax1s" & a=$!
"$bin/with_axum" & b=$!
trap 'kill $a $b' EXIT
sleep 1
list=$(seq -s, 1 100 | sed 's/,$//')
ask() { oha -z 3s -c 64 --no-tui --output-format json "$@" | sed -n 's/.*"requestsPerSec": *\([0-9]*\).*/\1/p'; }
for round in 1 2 3; do
  for port in 18801 18802; do
    [ $port = 18801 ] && name=ax1s || name=axum
    echo "$name  text $(ask http://127.0.0.1:$port/)  json+parameter $(ask http://127.0.0.1:$port/users/42)  read json $(ask -m POST -H 'content-type: application/json' -d "[$list]" http://127.0.0.1:$port/count)"
  done
done
