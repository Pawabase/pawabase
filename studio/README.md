# Studio

Optional service of the instance: the Studio app, built with [TanStack Start](https://tanstack.com/start). One Node server draws the page shell,
serves the built files, and, for a self-hosted instance, signs the operator's session.

```
make studio                                   # or: docker compose --profile studio up -d --build
open http://localhost:43519                   # sign in with ADMIN_TOKEN from .env
```

The same Studio is built two ways. `npm run build` is the one inside Pawabase. `npm run build:cloud` is the one Pawabase Cloud serves, where Cloud signs
people in; every release carries it as `studio-cloud.tar.gz`, and Cloud names the release it wants.

Development: `npm ci && npm run dev` (port 3100). `npm test`, `npm run typecheck`, `npm run check:ui` (the design standards in `DESIGN.md`).

## Layout

```
src/
  routes/        file-based routes (TanStack Router). __root, login, _studio (the signed-in frame), one file per page, and the server routes
                 session.ts, config[.]json.ts, healthz.ts
  server/        server-only code: environment, signing the operator's session (*.server.ts)
  app/           the Studio shell
    core/          addresses, the API client, the project connection, navigation, theme
    shell/         frame, top bar, sidebar, terminal, command search, guide
    routing/       what routes share: opening a project, error boundaries
    errors/        not found, unavailable
    cloud/         the pieces that talk to Pawabase Cloud (kept apart so Studio can run without them)
  features/      one folder per page of Studio: its page (<Name>Page.jsx), its components and its helpers
  shared/        ui (design primitives), components (used by several features), lib, assets
  styles/        index.css: tokens and type roles
public/          favicons, brand, images
scripts/         check-ui.mjs
```

A feature never imports another feature's private files except through what it exports for that purpose (`traffic` is the shared one: its filters and
time ranges are used by logs and analytics). Everything is imported by absolute path from `@/`.

## How it runs

Pages draw in the browser, after sign-in (`defaultSsr: false`): the server has no per-user work. Its own routes:

- `GET /config.json`  what the app needs to open itself (mode, project, the API's address)
- `POST /session`     `{"password": ADMIN_TOKEN}` → a ten-minute service-role key signed with the instance's own key pair; five wrong tries a minute per address
- `GET /healthz`      liveness

The signing seed (`EDGE_SEED`) lives only in this optional service, never in the others. On a Cloud-run instance there is no seed: `/session`
refuses, and Studio is Cloud's.

Image: node build with tests, distroless Node runtime (non-root), read-only root, all capabilities dropped, no-new-privileges, memory and pid limits
(see `compose.yml`).

The gateway's `ALLOWED_ORIGINS` must include Studio's address (`make env` sets `http://localhost:43519`).

Not yet gated for self-hosting: pages that call Pawabase Cloud (Pawa, MCP tokens, Backups, project settings, usage limits).
