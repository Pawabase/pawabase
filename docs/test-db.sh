#!/bin/sh
# pawabase-test-db: the database tests use. It is in memory: all of it is gone when it stops.
docker start pawabase-test-db 2>/dev/null || docker run -d --name pawabase-test-db -e POSTGRES_PASSWORD=postgres -p 127.0.0.1:15440:5432 --tmpfs /var/lib/postgresql/data:size=2600m pawabase/postgres:1.0.0 postgres -c fsync=off -c max_connections=300 -c shared_buffers=128MB -c max_wal_size=256MB
