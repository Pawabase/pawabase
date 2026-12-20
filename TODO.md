# Open work (2026-12-19)

## Edge (`~/sillo.build/pawabase_gateway`, server 102.201.166.37)
- [ ] Origin certificate: create in Cloudflare (`pawabase.cloud`, `*.pawabase.cloud`), put `origin.pem` / `origin.key` in `/opt/pawabase_gateway/certs`, copy `dynamic/tls.yml.example` to `tls.yml`, then set SSL mode to Full (strict). Today Traefik serves its own self-signed certificate.
- [ ] Delete the two firewall rules for the operator's IP on 80/443 (security group `pawabase_gateway-edge`) once testing is finished, so only Cloudflare reaches the origin.
- [ ] WebSocket through the edge is unproven: test against a running `realtime`.
- [ ] First byte is ~2 s from Lagos via Cloudflare London: find out why (routing, Argo, TLS handshakes).
- [ ] Per-host route files are written by hand with `pawabase_gateway route`; Cloud needs to write them (HTTP provider or file push) when a project or environment is created.
- [ ] Rate limits are per Traefik node; billing quotas need the access log shipped to observability.
- [ ] Revocation: `denied` lives in each host's route file; Cloud has to push changes.
- [ ] The plugin is loaded as a local plugin; publish it (public repo with `.traefik.yml`) or keep syncing it with `deploy/sync-plugin.sh`.
- [ ] Nothing in `~/sillo.build/pawabase_gateway` is committed.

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
- Start the stack with `make up` (or `docker compose --profile objects up -d --build`): one `.env` holds everything.
- CONTRACTS.md and PORT.md still describe the old route table.
- Re-run the gatekit and idhub suites (not re-run after the control work).
