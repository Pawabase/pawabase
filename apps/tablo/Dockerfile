# Built from the repository root: docker build -f apps/tablo/Dockerfile .
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
COPY packages/gatekit /srv/packages/gatekit
WORKDIR /srv/apps/tablo
COPY apps/tablo/pyproject.toml apps/tablo/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY apps/tablo/tablo ./tablo
RUN useradd --system --uid 10001 tablo
USER tablo
EXPOSE 29653
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:29653/healthz').status==200 else 1)"
CMD ["/srv/apps/tablo/.venv/bin/uvicorn", "tablo.app:app", "--host", "0.0.0.0", "--loop", "uvloop", "--http", "httptools", "--backlog", "4096", "--port", "29653", "--timeout-keep-alive", "65", "--no-access-log", "--proxy-headers"]
