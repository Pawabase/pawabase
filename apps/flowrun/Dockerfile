# Built from the repository root: docker build -f apps/flowrun/Dockerfile .
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.11.32
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1
COPY packages/gatekit /srv/packages/gatekit
WORKDIR /srv/apps/flowrun
COPY apps/flowrun/pyproject.toml apps/flowrun/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY apps/flowrun/flowrun ./flowrun
RUN useradd --system --uid 10001 flowrun
USER flowrun
EXPOSE 46093
HEALTHCHECK --interval=10s --timeout=3s --retries=5 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:46093/healthz').status==200 else 1)"
CMD ["/srv/apps/flowrun/.venv/bin/uvicorn", "flowrun.app:app", "--host", "0.0.0.0", "--loop", "uvloop", "--http", "httptools", "--backlog", "4096", "--port", "46093", "--timeout-keep-alive", "65", "--no-access-log", "--proxy-headers"]
