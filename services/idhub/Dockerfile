# Built from the repository root: docker build -f services/idhub/Dockerfile .
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
COPY packages/gatekit /srv/packages/gatekit
WORKDIR /srv/services/idhub
COPY services/idhub/pyproject.toml services/idhub/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/idhub/idhub ./idhub
RUN useradd --system --uid 10001 idhub && mkdir -p storage && chown idhub storage
USER idhub
EXPOSE 38471
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:38471/healthz').status==200 else 1)"
CMD ["/srv/services/idhub/.venv/bin/uvicorn", "idhub.app:app", "--host", "0.0.0.0", "--loop", "uvloop", "--http", "httptools", "--backlog", "4096", "--port", "38471", "--timeout-keep-alive", "65", "--limit-concurrency", "250", "--proxy-headers"]
