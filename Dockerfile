# One image for serving, background work and MCP. `serve` is the Pawabase server: one process with identity, the management plane, the data plane, storage,
# flows, realtime, the MCP HTTP endpoint and the public entry point. `worker` and `scheduler` run separately (`serve` also supervises them
# unless PAWABASE_WORKER_MODE=external). `mcp` serves AI clients on stdin/stdout.
# Production Compose runs the service commands against managed platform services.

# ── Python dependencies and the package ────────────────────────────────────
FROM python:3.11-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
# git: the Pawabase kit is installed from its repository (see [tool.uv.sources]).
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir "uv>=0.8,<0.9"
WORKDIR /app
# Dependencies first, so a code change does not reinstall them.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# ── Runtime ────────────────────────────────────────────────────────────────
FROM python:3.11-slim AS runtime
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app \
    SILLO_ENV_FILE= \
    PAWABASE_HOST=0.0.0.0 \
    PAWABASE_PORT=8080 \
    PAWABASE_INTERNAL_HOST=0.0.0.0 \
    PAWABASE_INTERNAL_PORT=8001 \
    PAWABASE_CODE_PATH=/code
COPY --from=build /opt/venv /opt/venv
# The package runs from source, so there is no wheel to rebuild or to leave files out of.
COPY pawabase_server /app/pawabase_server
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
