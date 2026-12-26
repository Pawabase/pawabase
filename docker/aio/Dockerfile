# syntax=docker/dockerfile:1.7
# Pawabase in one container: Postgres (pgvector), Redis, the services, the gateway and Studio, started by a small supervisor.
# For trying Pawabase, local development and demos. It is built FROM the published part images, so it contains exactly those releases; a real
# instance runs them as separate containers (compose.yml), where each part updates on its own.
#   docker run -p 80:80 -p 43519:43519 -v pawabase:/data pawabase/pawabase
# Built from the repository root: docker build -f docker/aio/Dockerfile .
ARG REGISTRY=pawabase
ARG IDHUB_VERSION=latest
ARG TABLO_VERSION=latest
ARG STORAGE_API_VERSION=latest
ARG REALTIME_VERSION=latest
ARG FLOWRUN_VERSION=latest
ARG MAIL_VERSION=latest
ARG FUNCTIONS_VERSION=latest
ARG CONTROL_VERSION=latest
ARG LOGS_VERSION=latest
ARG GATEWAY_VERSION=latest
ARG STUDIO_VERSION=latest

FROM ${REGISTRY}/idhub:${IDHUB_VERSION} AS idhub
FROM ${REGISTRY}/tablo:${TABLO_VERSION} AS tablo
FROM ${REGISTRY}/storage_api:${STORAGE_API_VERSION} AS storage_api
FROM ${REGISTRY}/realtime:${REALTIME_VERSION} AS realtime
FROM ${REGISTRY}/flowrun:${FLOWRUN_VERSION} AS flowrun
FROM ${REGISTRY}/mail:${MAIL_VERSION} AS mail
FROM ${REGISTRY}/functions:${FUNCTIONS_VERSION} AS functions
FROM ${REGISTRY}/control:${CONTROL_VERSION} AS control
FROM ${REGISTRY}/logs:${LOGS_VERSION} AS logs
FROM ${REGISTRY}/gateway:${GATEWAY_VERSION} AS gateway
FROM ${REGISTRY}/studio:${STUDIO_VERSION} AS studio
FROM gcr.io/distroless/nodejs22-debian12 AS node

# The services' own code, without the libraries each part brings: here they all use the one set in apps/together.
FROM python:3.12-slim AS code
COPY --from=idhub /srv/apps/idhub /srv/apps/idhub
COPY --from=tablo /srv/apps/tablo /srv/apps/tablo
COPY --from=storage_api /srv/apps/storage_api /srv/apps/storage_api
COPY --from=realtime /srv/apps/realtime /srv/apps/realtime
COPY --from=flowrun /srv/apps/flowrun /srv/apps/flowrun
COPY --from=mail /srv/apps/mail /srv/apps/mail
COPY --from=functions /srv/apps/functions /srv/apps/functions
COPY --from=control /srv/apps/control /srv/apps/control
COPY --from=logs /srv/apps/logs /srv/apps/logs
RUN rm -rf /srv/apps/*/.venv && for s in /srv/apps/*; do ln -s ../together/.venv "$s/.venv"; done

# The same base the Python parts were built on, so their virtual environments find their interpreter where they left it.
FROM python:3.12-slim
ARG VERSION=dev
LABEL org.opencontainers.image.title="Pawabase (all in one)" \
      org.opencontainers.image.description="Pawabase in a single container, for trying it and for development" \
      org.opencontainers.image.version=$VERSION \
      org.opencontainers.image.source="https://github.com/Pawabase/pawabase"
RUN apt-get update && apt-get install -y --no-install-recommends postgresql postgresql-contrib postgresql-17-pgvector redis-server supervisor ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* /etc/redis/redis.conf \
    && cd /usr/lib/postgresql/17/lib && rm -rf llvmjit* bitcode /usr/lib/*/libLLVM.so* /usr/lib/*/libz3.so*   # Postgres's compiler for long queries: 160 MB. It runs without
ENV PYTHONUNBUFFERED=1 PGBIN=/usr/lib/postgresql/17/bin

COPY packages/gatekit /srv/packages/gatekit
COPY --from=code /srv/apps /srv/apps
COPY --from=functions /srv/runner.wasm /srv/runner.wasm
COPY --from=functions /usr/local/bin/spin /usr/local/bin/esbuild /usr/local/bin/
COPY --from=gateway /usr/local/bin/traefik /usr/local/bin/traefik
COPY --from=gateway /plugins-local /plugins-local
COPY --from=gateway /gateway /gateway
COPY --from=node /nodejs /nodejs
COPY --from=studio /app /srv/studio

# One set of libraries for every service, in one process or each in its own.
COPY apps/together/pyproject.toml apps/together/uv.lock /srv/apps/together/
RUN pip install --no-cache-dir uv==0.11.32 && cd /srv/apps/together \
    && UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev --no-install-project --compile-bytecode --no-cache && pip uninstall -qy uv
COPY apps/together/together /srv/apps/together/together

# compiled ahead, so a small CPU does not spend its first start on it
RUN for s in idhub tablo storage_api realtime flowrun mail functions control logs together; do python -m compileall -q /srv/apps/$s/$s; done
# the runner too: compiling it takes more memory than a small server has
RUN cd /srv/apps/functions && FUNCTIONS_DATA=/tmp/functions .venv/bin/python -m functions.warm && rm -rf /tmp/functions

COPY docker/db/init.sh /aio/db-init.sh
COPY docker/db/roles.sql /aio/db-roles.sql
COPY docker/db/mail.sh /aio/db-mail.sh
COPY bin/setup.py /aio/bin/setup.py
COPY docker/aio/entrypoint.sh docker/aio/database.sh docker/aio/service.sh docker/aio/release.json docker/profile.sh docker/aio/supervisord.conf /aio/
RUN chmod +x /aio/entrypoint.sh /aio/service.sh /aio/db-init.sh \
    && mkdir -p /data && ln -sf /data/.env /aio/.env

EXPOSE 80 443 43519
VOLUME /data
HEALTHCHECK --interval=15s --timeout=5s --start-period=300s --retries=5 CMD curl -fsS http://127.0.0.1:80/healthz/control >/dev/null || exit 1
ENTRYPOINT ["/aio/entrypoint.sh"]
