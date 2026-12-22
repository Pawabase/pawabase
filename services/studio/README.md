# Studio

Optional service of the instance: the built Studio app plus a small Go server (`server/`) that also signs the operator's session.

```
make studio                                   # or: docker compose --profile studio up -d --build
open http://localhost:43519                   # sign in with ADMIN_TOKEN from .env
```

- `web/`    the Studio app (Vite + React). `npm ci && npm run dev` for development, `npm run check:ui` for the design standards.
- `server/` static server (single-page fallback, pre-gzipped assets, immutable caching), `GET /config.json`, `POST /session`, `/healthz`.
- Image: three stages (node build, go build with tests, distroless non-root runtime, ~26 MB), BuildKit cache mounts, read-only root,
  all capabilities dropped, no-new-privileges, memory and pid limits (see `compose.yml`).

Sign-in: the password (ADMIN_TOKEN) is exchanged for a ten-minute service-role key signed with `EDGE_SEED`, which only this service holds.
On a Cloud-run instance there is no `EDGE_SEED`: `/session` refuses, and Studio is Cloud's.

The gateway's `ALLOWED_ORIGINS` must include Studio's address (`make env` sets `http://localhost:43519`).

Not yet gated for self-hosting: pages that call Pawabase Cloud (Pawa, MCP tokens, Backups, project settings, usage limits).
