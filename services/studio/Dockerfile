# syntax=docker/dockerfile:1.7
# The instance's Studio: the built web app plus a small static server that also signs the operator's session.
# Built from the repository root: docker build -f services/studio/Dockerfile .
#
# Three stages: the web build (node), the server (go, static binary), and the runtime, which holds nothing but the binary and the built files
# (distroless, no shell, no package manager, non-root).

# ── web: the static Studio app ───────────────────────────────────────────────────────────────────────────────────────
FROM --platform=$BUILDPLATFORM node:22-alpine AS web
WORKDIR /web
ENV npm_config_update_notifier=false npm_config_fund=false npm_config_audit=false
COPY services/studio/web/package.json services/studio/web/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --prefer-offline
COPY services/studio/web/ ./
RUN npm run build \
 # text assets are compressed once here; the server hands the .gz to clients that accept it
 && find dist -type f \( -name '*.js' -o -name '*.css' -o -name '*.html' -o -name '*.svg' -o -name '*.json' \) -exec gzip -9 -k {} +

# ── server: one static Go binary ─────────────────────────────────────────────────────────────────────────────────────
FROM --platform=$BUILDPLATFORM golang:1.22-alpine AS server
WORKDIR /src
COPY services/studio/server/go.mod ./
COPY services/studio/server/*.go ./
ARG TARGETOS TARGETARCH
RUN --mount=type=cache,target=/root/.cache/go-build --mount=type=cache,target=/go/pkg/mod \
    go test ./... \
 && CGO_ENABLED=0 GOOS=$TARGETOS GOARCH=$TARGETARCH go build -trimpath -ldflags "-s -w" -o /out/studio .

# ── runtime ──────────────────────────────────────────────────────────────────────────────────────────────────────────
FROM gcr.io/distroless/static-debian12:nonroot
ARG VERSION=dev
LABEL org.opencontainers.image.title="Pawabase Studio" \
      org.opencontainers.image.description="Studio for one Pawabase instance" \
      org.opencontainers.image.version=$VERSION \
      org.opencontainers.image.source="https://github.com/Pawabase/pawabase-instance"
COPY --from=server /out/studio /studio
COPY --from=web /web/dist /www
ENV STUDIO_ROOT=/www STUDIO_PORT=43519
EXPOSE 43519
USER 65532:65532
HEALTHCHECK --interval=10s --timeout=3s --start-period=2s --retries=5 CMD ["/studio", "-healthcheck"]
ENTRYPOINT ["/studio"]
