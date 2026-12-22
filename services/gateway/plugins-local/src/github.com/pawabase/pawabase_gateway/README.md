# pawabase_gateway

The Traefik plugin inside every Pawabase instance's `gateway` container (`services/gateway`). One gateway belongs to one project; nothing in it
is shared or names another project.

- Checks the signed API key (Ed25519, no database, no network), then sets `x-pb-role`, `x-pb-key` and `x-pb-scopes` for the services and strips
  any `x-pb-*` the client sent.
- Answers CORS preflights from `ALLOWED_ORIGINS`, rate-limits per key (`RATE_PER_MINUTE`), refuses revoked keys (`DENIED_KEYS`).
- Lets through the routes the instance marks open (`/.well-known/pawabase-open-routes` on `control`) and `/.well-known/`.
- `pawabase_gateway keygen | sign` (in `cmd/`) makes a key pair and signs keys for tests.

Settings come from the project's `.env`; `services/gateway/entrypoint.sh` fills them into the route table. Run the tests with `go test ./...`.
