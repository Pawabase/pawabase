#!/bin/sh
# pbcore-test-db: the database tests use
docker start pbcore-test-db 2>/dev/null || docker run -d --name pbcore-test-db -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:15440:5432 --tmpfs /var/lib/postgresql/data:size=1800m pawabase/postgres:1.0.0 postgres -c fsync=off -c max_connections=200 -c shared_buffers=64MB
