---
name: debugging
description: Symptom to cause table for an instance that will not start or answer.
---

# Debugging

Start with `bin/pawabase doctor`, then `bin/pawabase logs <service>`.

| Symptom | Likely cause |
| --- | --- |
| `set POSTGRES_PASSWORD in .env` | no `.env`: `bin/pawabase setup` |
| a service is `unhealthy` | wait (slow Docker VM), then its logs; check db and pgbouncer are healthy first |
| Studio: "Send a valid API key" | Studio was built without the env file; rebuild with `--env-file` |
| Studio sign-in 429 | five wrong tokens a minute from one IP; wait |
| Studio: "couldn't open this project" | gateway or control not reachable; `bin/pawabase status` |
| Storage "provider could not be reached" | `OBJECTS_*` partly set so the S3 backend is chosen; clear them for local files |
| port already in use | change `*_HOST_PORT` in `.env`, or stop what uses it |
| schema changes not seen by tablo | tablo uses the direct `TABLO_LISTEN_URL` for NOTIFY; check it reaches `db` |
| prod overlay: app crashes writing a file | read-only root; mount a volume for that path |
