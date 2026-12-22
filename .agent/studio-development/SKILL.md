---
name: studio-development
description: Layout, commands and conventions of apps/studio, the TanStack Start dashboard.
---

# Studio

`apps/studio` is TanStack Start with `defaultSsr: false`: pages render in the browser, the Node server only serves assets and three routes.

- `src/routes/` file-based routes. `_studio` is the layout route; its `beforeLoad` runs `openProject`, which detects self-hosted mode, connects and fetches the session, or redirects to `/login?next=`.
- `src/server/` the server routes: `POST /session` (Ed25519 service-role JWT from `STUDIO_EDGE_SEED`, 10 minutes, constant-time admin-token check, throttled), `GET /config.json`, `GET /healthz`.
- `src/features/<area>/` one folder per page area; `src/app/{core,shell,routing,errors,cloud}`; `src/shared/{ui,components,dashboard,lib,assets}`; `src/styles/`.
- Pages that need Pawabase Cloud use `cloudOnly(Page, {title, why})` from `shared/components/CloudOnly.jsx`: they say why instead of erroring when self-hosted.
- The root route's `beforeLoad` does not rerun on client navigation. Put per-navigation work in `_studio` or the page route.

Commands: `npm ci`, `npm run dev`, `npm test` (vitest), `npx tsc --noEmit`, `npm run build`. The image is a node build plus distroless runtime.

Style: plain words for builders, no workers/queues/infra in the UI, no decorative pills, minimal colour, controls `h-control` + `rounded-control`.
