# One image for serving, background work and MCP. `serve` is the Pawabase server: one process with identity, the management plane, the data plane, storage,
# flows, realtime, the MCP HTTP endpoint and the public entry point. `worker` and `scheduler` run separately (`serve` also supervises them
# unless PAWABASE_WORKER_MODE=external). `mcp` serves AI clients on stdin/stdout.
# Production Compose runs the service commands against managed platform services.

# ── Python dependencies and the package ────────────────────────────────────
FROM python:3.11-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
# git: kept for dependencies that may be installed from a repository.
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir "uv>=0.8,<0.9"
WORKDIR /app
# Dependencies first, so a code change does not reinstall them.
COPY pyproject.toml uv.lock ./
# `sonar`: Textual, for Sonar (the terminal app that follows failures across the platform: make sonar on the server).
RUN uv sync --frozen --no-dev --no-install-project --extra sonar

# ── Runtime ────────────────────────────────────────────────────────────────
FROM python:3.11-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app:/app/sonar \
    SILLO_ENV_FILE= \
    PAWABASE_HOST=0.0.0.0 \
    PAWABASE_PORT=8080 \
    PAWABASE_INTERNAL_HOST=0.0.0.0 \
    PAWABASE_INTERNAL_PORT=8001 \
    PAWABASE_CODE_PATH=/code
# pg_dump, pg_restore and pg_dumpall 16 for `pawabase-server plane` (moving a plane's databases). Debian's own are older and can't
# dump a Postgres 16 server, so they come from the PostgreSQL project's apt repository (its key fetched with Python: no curl here).
RUN set -eux; . /etc/os-release; \
    python -c "import urllib.request; urllib.request.urlretrieve('https://www.postgresql.org/media/keys/ACCC4CF8.asc', '/usr/share/keyrings/pgdg.asc')"; \
    echo "deb [signed-by=/usr/share/keyrings/pgdg.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" > /etc/apt/sources.list.d/pgdg.list; \
    apt-get update; apt-get install -y --no-install-recommends postgresql-client-16; \
    rm -rf /var/lib/apt/lists/*; pg_dump --version
COPY --from=build /opt/venv /opt/venv
# The package runs from source, so there is no wheel to rebuild or to leave files out of.
COPY pawabase_server /app/pawabase_server
# Sonar reads the agent's traces API like any client would; it ships here so `make sonar` needs nothing installed on the server.
COPY sonar/pawabase_sonar /app/sonar/pawabase_sonar
COPY docker/entrypoint.sh /usr/local/bin/entrypoint
RUN chmod +x /usr/local/bin/entrypoint \
    && useradd --create-home --uid 10001 pawabase \
    && mkdir -p /code \
    && chown -R pawabase:pawabase /code
USER pawabase
WORKDIR /home/pawabase
EXPOSE 8080 8001
HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)"
ENTRYPOINT ["entrypoint"]
CMD ["serve"]
