# Built from the repository root: docker build -f services/storage_api/Dockerfile .
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
COPY packages/gatekit /srv/packages/gatekit
WORKDIR /srv/services/storage_api
COPY services/storage_api/pyproject.toml services/storage_api/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/storage_api/storage_api ./storage_api
RUN useradd --system --uid 10001 storage_api && mkdir -p /data/files && chown storage_api /data/files
USER storage_api
EXPOSE 35219
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:35219/healthz').status==200 else 1)"
CMD ["/srv/services/storage_api/.venv/bin/uvicorn", "storage_api.app:app", "--host", "0.0.0.0", "--loop", "uvloop", "--http", "httptools", "--backlog", "4096", "--port", "35219", "--timeout-keep-alive", "65", "--proxy-headers"]
