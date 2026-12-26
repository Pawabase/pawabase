#!/bin/sh
# Writes .env with new random secrets. Never changes one that is there.
set -eu
cd "$(dirname "$0")"
[ -e .env ] && { echo ".env is there already; nothing changed"; exit 0; }
word() { LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c "$1"; }
umask 077
port="${PORT:-8000}"
cat > .env <<EOF
PORT=$port
PUBLIC_URL=${PUBLIC_URL:-http://localhost:$port}
POSTGRES_PASSWORD=$(word 40)
# Everything sealed in the database is sealed with this. Keep a copy: losing it loses them
PAWABASE_SECRET=$(word 64)
PUBLISHABLE_KEY=pb_pk_$(word 40)
SECRET_KEY=pb_sk_$(word 40)
# The first person who can open Studio
ADMIN_EMAIL=${ADMIN_EMAIL:-admin@example.com}
ADMIN_PASSWORD=$(word 20)
EOF
echo "Wrote .env. Start with: docker compose up -d   Then open ${PUBLIC_URL:-http://localhost:$port}/studio/ and sign in with ADMIN_EMAIL and ADMIN_PASSWORD from .env"
