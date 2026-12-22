# Open work (2026-12-19)

## Gateway (`services/gateway`, one container per instance on 80/443)
- [ ] Public HTTPS: Cloudflare origin certificate for the project's host into `deploy/certs` (`origin.pem`, `origin.key`), SSL mode Full (strict), firewall to Cloudflare IPs only; Cloud creates the DNS record.
- [ ] WebSocket through the gateway is unproven: test against a running `realtime`.
- [ ] Revocation: `DENIED_KEYS` is read when the gateway starts; a live push is not built.
- [ ] Rate limits are per gateway (one per instance), which is enough; billing quotas come from the logs service.

## Instance (`~/sillo.build/pawabase-instance`)
- [ ] Services verify the signed key themselves (`gatekit` stops resolving keys through `idhub`); API keys, the environment registry and data policies leave `idhub`.
- [ ] Management routes move from `/platform/v1/envs/{env}/…` to `/<service>/v1/manage/…`.
- [ ] Rebuild and restart the containers (they still run the code from before the agents finished); then a live end-to-end check across all services behind Traefik.
- [ ] Merge the "Asked for" list in `CONTRACTS.md`; update `PORT.md`.
- [ ] Split `control` (observe / mail+secrets / management tools) and move Pawa (builder) out of `ai`.
- [ ] Compose: the instance still publishes every service port to the host; close them so only Traefik is reachable.
- [ ] Nothing here is committed. Snapshots are in `~/sillo.build/.snapshots/`.

## Cloud (`~/sillo.build/pawabase-cloud`)
- [ ] 18 tests in `backend/tests/test_projects.py` still create shared projects and fail; other test files (billing, marketplace, integrations, transfer, upgrade) not run since the change.
- [ ] Shared-project machinery (planes, Pxxl databases, upgrade-to-dedicated, shared metering) is still in the code for the projects that exist; remove it when they are moved.
- [ ] Cloud has to create environments (databases, key pair, service set, edge route) and sign keys; none of that exists yet.
- [ ] Dashboard: every `/envs/${env}` call (42) and `/studio` call (52) assumes the old routes.

## Environments
- [ ] Remove `env` from the instance services (not started: plan: `~/sillo.build/.port-progress/env-removal.md`; Cursor brief: `ENV-REMOVAL-PROMPT.md`).

## Environment removal (2026-12-20)

Done in code and tests for every service (no `{env}`, no `x-environment`, flat `rows` schema `pb`, management routes under each service's own `/manage` prefix).

Still open:
- The local databases were made by the old code and still have `env` columns (tablo, idhub, flowrun, control, storage_api, realtime, ai). Writes such as `POST /rest/v1/manage/resources` return 500 until they are recreated: `docker compose down -v` then `make up`. Fresh databases are what the test suites already exercise.
- `deploy/bootstrap.py` still calls the old `/envs` routes. It must create the service keys through `POST /platform/v1/keys` instead.
- Start the stack with `make up` (or `docker compose up -d --build`): one `.env` holds everything.
- CONTRACTS.md and PORT.md still describe the old route table.
- Re-run the gatekit and idhub suites (not re-run after the control work).
