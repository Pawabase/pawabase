# Built from the repository root: docker build -f services/tendo/Dockerfile .
FROM python:3.12-slim-bookworm
# pg_dump must match the server's major version (16): take it from PostgreSQL's own repository
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
 && install -d /usr/share/postgresql-common/pgdg \
 && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
 && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt bookworm-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
 && apt-get update && apt-get install -y --no-install-recommends postgresql-client-16 \
 && apt-get purge -y curl gnupg && apt-get autoremove -y && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
COPY packages/vetto /srv/packages/vetto
COPY packages/gatekit /srv/packages/gatekit
WORKDIR /srv/services/tendo
COPY services/tendo/pyproject.toml services/tendo/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/tendo/tendo ./tendo
RUN useradd --system --uid 10001 tendo
USER tendo
EXPOSE 27364
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:27364/healthz').status==200 else 1)"
CMD ["/srv/services/tendo/.venv/bin/uvicorn", "tendo.app:app", "--host", "0.0.0.0", "--port", "27364", "--proxy-headers"]
