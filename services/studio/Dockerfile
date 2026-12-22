# syntax=docker/dockerfile:1.7
# The instance's Studio: a TanStack Start app. One Node server renders the page shell, serves the built files (pre-compressed) and signs the
# operator's session. Built from the repository root: docker build -f services/studio/Dockerfile .
#
# Two stages: build (node, with the tests and type check), and the runtime, which holds only the bundled server and the built files
# (distroless Node, no shell, no package manager, non-root).

# ── build ───────────────────────────────────────────────────────────────────────────────────────────────────────────
FROM --platform=$BUILDPLATFORM node:22-alpine AS build
WORKDIR /app
ENV npm_config_update_notifier=false npm_config_fund=false npm_config_audit=false
COPY services/studio/package.json services/studio/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --prefer-offline
COPY services/studio/ ./
RUN npm test && npm run build

# ── runtime ─────────────────────────────────────────────────────────────────────────────────────────────────────────
FROM gcr.io/distroless/nodejs22-debian12:nonroot
ARG VERSION=dev
LABEL org.opencontainers.image.title="Pawabase Studio" \
      org.opencontainers.image.description="Studio for one Pawabase instance" \
      org.opencontainers.image.version=$VERSION \
      org.opencontainers.image.source="https://github.com/Pawabase/pawabase-instance"
WORKDIR /app
COPY --from=build /app/.output ./
ENV NODE_ENV=production HOST=0.0.0.0 PORT=43519
EXPOSE 43519
USER 65532:65532
HEALTHCHECK --interval=10s --timeout=3s --start-period=3s --retries=5 \
  CMD ["/nodejs/bin/node", "-e", "fetch('http://127.0.0.1:'+process.env.PORT+'/healthz').then(r=>process.exit(r.ok?0:1),()=>process.exit(1))"]
CMD ["server/index.mjs"]
